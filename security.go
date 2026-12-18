package main

import (
	"context"
	"crypto/rand"
	"crypto/sha256"
	"crypto/subtle"
	"crypto/tls"
	"crypto/x509"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"log"
	"net/http"
	"net/netip"
	"os"
	"regexp"
	"slices"
	"strings"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgconn"
)

const clientIPHeader = "X-Booking-Client-IP"

type principal struct {
	id   string
	role string
}

type principalKey struct{}

func requestPrincipal(r *http.Request) principal {
	p, _ := r.Context().Value(principalKey{}).(principal)
	return p
}

func (p principal) bookingOwner() string {
	if p.role == "member" {
		return p.id
	}
	return ""
}

type security struct {
	store       *Store
	adminHash   [32]byte
	allow, deny []netip.Prefix
}

func tokenHash(token string) ([32]byte, bool) {
	key, err := hex.DecodeString(token)
	if err != nil || len(key) != 32 || len(token) != 64 {
		return [32]byte{}, false
	}
	return sha256.Sum256(key), true
}

func parsePrefixes(value string) ([]netip.Prefix, error) {
	var result []netip.Prefix
	if strings.TrimSpace(value) == "" {
		return result, nil
	}
	for _, part := range strings.Split(value, ",") {
		prefix, err := netip.ParsePrefix(strings.TrimSpace(part))
		if err != nil || prefix.Addr().Is4In6() {
			return nil, fmt.Errorf("некорректная сеть ACL %q", part)
		}
		result = append(result, prefix.Masked())
	}
	return result, nil
}

func newSecurity(store *Store, admin, allow, deny string) (*security, error) {
	hash, ok := tokenHash(admin)
	if !ok {
		return nil, errors.New("BOOKING_ADMIN_TOKEN должен содержать 32 байта в hex")
	}
	allowed, err := parsePrefixes(allow)
	if err != nil {
		return nil, fmt.Errorf("BOOKING_ALLOW_CIDRS: %w", err)
	}
	denied, err := parsePrefixes(deny)
	if err != nil {
		return nil, fmt.Errorf("BOOKING_DENY_CIDRS: %w", err)
	}
	if len(allowed) == 0 && len(denied) == 0 {
		return nil, errors.New("нужна хотя бы одна сеть ACL")
	}
	return &security{store: store, adminHash: hash, allow: allowed, deny: denied}, nil
}

func gatewayTLS(caPath string) (*tls.Config, error) {
	pem, err := os.ReadFile(caPath)
	if err != nil {
		return nil, err
	}
	roots := x509.NewCertPool()
	if !roots.AppendCertsFromPEM(pem) {
		return nil, errors.New("не удалось загрузить CA для HAProxy")
	}
	return &tls.Config{
		MinVersion: tls.VersionTLS12,
		ClientAuth: tls.RequireAndVerifyClientCert,
		ClientCAs:  roots,
		VerifyConnection: func(state tls.ConnectionState) error {
			return state.PeerCertificates[0].VerifyHostname("booking-gateway")
		},
	}, nil
}

func containsIP(prefixes []netip.Prefix, ip netip.Addr) bool {
	return slices.ContainsFunc(prefixes, func(prefix netip.Prefix) bool { return prefix.Contains(ip) })
}

func (s *security) acl(next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		// ListenAndServeTLS принимает только соединения от проверенного HAProxy.
		if r.TLS == nil || len(r.TLS.VerifiedChains) == 0 {
			writeError(w, http.StatusForbidden, "нужен доверенный шлюз")
			return
		}
		values := r.Header.Values(clientIPHeader)
		if len(values) == 0 && r.Method == http.MethodGet && r.URL.Path == "/health" {
			// Активная проверка HAProxy идёт по mTLS без клиентского адреса.
			next.ServeHTTP(w, r)
			return
		}
		var ip netip.Addr
		if len(values) == 1 {
			ip, _ = netip.ParseAddr(values[0])
			ip = ip.Unmap()
		}
		if !ip.IsValid() || ip.Zone() != "" || containsIP(s.deny, ip) ||
			(len(s.allow) > 0 && !containsIP(s.allow, ip)) {
			writeError(w, http.StatusForbidden, "IP запрещён")
			return
		}
		next.ServeHTTP(w, r)
	})
}

func (s *security) require(next http.HandlerFunc, roles ...string) http.HandlerFunc {
	if s == nil {
		return next
	}
	return func(w http.ResponseWriter, r *http.Request) {
		scheme, credential, _ := strings.Cut(r.Header.Get("Authorization"), " ")
		hash, valid := tokenHash(credential)
		if !strings.EqualFold(scheme, "Bearer") || !valid {
			unauthorized(w)
			return
		}
		p := principal{id: "admin:bootstrap", role: "admin"}
		if subtle.ConstantTimeCompare(hash[:], s.adminHash[:]) != 1 {
			err := s.store.pool.QueryRow(r.Context(),
				"SELECT id, role FROM booking_users WHERE token_hash = $1", hash[:]).Scan(&p.id, &p.role)
			if errors.Is(err, pgx.ErrNoRows) {
				unauthorized(w)
				return
			}
			if err != nil {
				log.Printf("lookup principal: %v", err)
				writeError(w, http.StatusInternalServerError, "internal error")
				return
			}
		}
		if !slices.Contains(roles, p.role) {
			writeError(w, http.StatusForbidden, "недостаточно прав")
			return
		}
		next(w, r.WithContext(context.WithValue(r.Context(), principalKey{}, p)))
	}
}

func unauthorized(w http.ResponseWriter) {
	w.Header().Set("WWW-Authenticate", "Bearer")
	writeError(w, http.StatusUnauthorized, "нужен действующий токен")
}

var userName = regexp.MustCompile(`^[a-z][a-z0-9_-]{0,31}$`)

func decodeAccount(w http.ResponseWriter, r *http.Request, payload any) error {
	d := json.NewDecoder(http.MaxBytesReader(w, r.Body, 4<<10))
	d.DisallowUnknownFields()
	if err := d.Decode(payload); err != nil {
		return err
	}
	if d.Decode(new(any)) != io.EOF {
		return errors.New("требуется один объект JSON")
	}
	return nil
}

func validRole(role string) bool { return role == "member" || role == "viewer" }

func (s *security) createUser(w http.ResponseWriter, r *http.Request) {
	var req struct {
		Name string `json:"name"`
		Role string `json:"role"`
	}
	if decodeAccount(w, r, &req) != nil || !userName.MatchString(req.Name) || !validRole(req.Role) {
		writeError(w, http.StatusBadRequest, "некорректное имя или роль")
		return
	}
	var token [32]byte
	rand.Read(token[:])
	hash := sha256.Sum256(token[:])
	var id string
	err := s.store.pool.QueryRow(r.Context(),
		"INSERT INTO booking_users (name, role, token_hash) VALUES ($1, $2, $3) RETURNING id",
		req.Name, req.Role, hash[:]).Scan(&id)
	if err != nil {
		var pgErr *pgconn.PgError
		if errors.As(err, &pgErr) && pgErr.Code == "23505" {
			writeError(w, http.StatusConflict, "имя пользователя занято")
			return
		}
		log.Printf("create user: %v", err)
		writeError(w, http.StatusInternalServerError, "internal error")
		return
	}
	w.Header().Set("Cache-Control", "no-store")
	writeJSON(w, http.StatusCreated, map[string]string{"id": id, "name": req.Name, "role": req.Role, "token": hex.EncodeToString(token[:])})
}

func (s *security) updateRole(w http.ResponseWriter, r *http.Request) {
	var req struct {
		Role string `json:"role"`
	}
	if decodeAccount(w, r, &req) != nil || !validRole(req.Role) {
		writeError(w, http.StatusBadRequest, "некорректная роль")
		return
	}
	result, err := s.store.pool.Exec(r.Context(), "UPDATE booking_users SET role = $1 WHERE name = $2",
		req.Role, r.PathValue("name"))
	if err != nil {
		log.Printf("update role: %v", err)
		writeError(w, http.StatusInternalServerError, "internal error")
		return
	}
	if result.RowsAffected() == 0 {
		writeError(w, http.StatusNotFound, "пользователь не найден")
		return
	}
	w.WriteHeader(http.StatusNoContent)
}
