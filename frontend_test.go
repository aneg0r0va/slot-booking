package main

import (
	"context"
	"crypto/sha256"
	"crypto/tls"
	"crypto/x509"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"os"
	"strings"
	"testing"
	"time"
)

func TestFrontendAssetsAndPolicy(t *testing.T) {
	for path, kind := range map[string]string{"/": "text/html", "/ui/app.js": "text/javascript", "/ui/style.css": "text/css"} {
		t.Run(path, func(t *testing.T) {
			w := httptest.NewRecorder()
			serveFrontend(w, httptest.NewRequest("GET", path, nil))
			if w.Code != 200 || !strings.Contains(w.Header().Get("Content-Type"), kind) || w.Body.Len() == 0 {
				t.Fatalf("asset missing: status=%d type=%s", w.Code, w.Header().Get("Content-Type"))
			}
			csp := w.Header().Get("Content-Security-Policy")
			if !strings.Contains(csp, "script-src 'self'") || strings.Contains(csp, "unsafe-inline") || !strings.Contains(csp, "frame-ancestors 'none'") {
				t.Fatal("missing restrictive content policy")
			}
		})
	}
	w := httptest.NewRecorder()
	serveFrontend(w, httptest.NewRequest("HEAD", "/", nil))
	if w.Body.Len() != 0 {
		t.Fatal("HEAD returned a body")
	}
	w = httptest.NewRecorder()
	serveFrontend(w, httptest.NewRequest("GET", "/ui/../../.env", nil))
	if w.Code != http.StatusNotFound {
		t.Fatal("unknown asset was served")
	}
}

func TestFrontendProtectedRoutes(t *testing.T) {
	s, err := newSecurity(nil, strings.Repeat("a", 64), "127.0.0.1/32", "")
	if err != nil {
		t.Fatal(err)
	}
	h := &Handler{security: s}
	for _, path := range []string{"/bookings", "/session"} {
		r := httptest.NewRequest("GET", path, nil)
		r.TLS = &tls.ConnectionState{VerifiedChains: [][]*x509.Certificate{{}}}
		r.Header.Set(clientIPHeader, "127.0.0.1")
		w := httptest.NewRecorder()
		h.routes().ServeHTTP(w, r)
		if w.Code != http.StatusUnauthorized {
			t.Fatalf("%s: anonymous status %d", path, w.Code)
		}
	}
}

func TestFrontendListRBACWithPostgres(t *testing.T) {
	dsn := os.Getenv("BVS_FRONTEND_TEST_DSN")
	if dsn == "" {
		t.Skip("set BVS_FRONTEND_TEST_DSN to an isolated PostgreSQL test database")
	}
	ctx := context.Background()
	store, err := NewStore(ctx, dsn)
	if err != nil {
		t.Fatal(err)
	}
	defer store.Close()
	suffix := fmt.Sprint(time.Now().UnixNano())
	owner := "account:test-member-" + suffix
	other := "account:test-other-" + suffix
	memberToken, viewerToken := strings.Repeat("b", 64), strings.Repeat("c", 64)
	for i, entry := range []struct{ id, role, token string }{{owner, "member", memberToken}, {other, "viewer", viewerToken}} {
		bytes, _ := hex.DecodeString(entry.token)
		hash := sha256.Sum256(bytes)
		_, err := store.pool.Exec(ctx, "INSERT INTO booking_users(id,name,role,token_hash) VALUES($1,$2,$3,$4)", entry.id, fmt.Sprintf("test%d_%s", i, suffix), entry.role, hash[:])
		if err != nil {
			t.Fatal(err)
		}
	}
	defer func() {
		_, _ = store.pool.Exec(ctx, "DELETE FROM bookings WHERE user_id = ANY($1)", []string{owner, other})
		_, _ = store.pool.Exec(ctx, "DELETE FROM booking_users WHERE id = ANY($1)", []string{owner, other})
	}()
	for i, user := range []string{owner, other, owner} {
		if _, err := store.Create(ctx, fmt.Sprintf("resource-%s-%d", suffix, i), user, time.Now().Add(24*time.Hour).Truncate(time.Hour)); err != nil {
			t.Fatal(err)
		}
	}
	s, err := newSecurity(store, strings.Repeat("a", 64), "127.0.0.1/32", "")
	if err != nil {
		t.Fatal(err)
	}
	h := (&Handler{security: s, store: store}).routes()
	request := func(path, token string) *httptest.ResponseRecorder {
		r := httptest.NewRequest("GET", path, nil)
		r.TLS = &tls.ConnectionState{VerifiedChains: [][]*x509.Certificate{{}}}
		r.Header.Set(clientIPHeader, "127.0.0.1")
		r.Header.Set("Authorization", "Bearer "+token)
		w := httptest.NewRecorder()
		h.ServeHTTP(w, r)
		return w
	}
	for _, entry := range []struct{ role, token string }{{"admin", strings.Repeat("a", 64)}, {"member", memberToken}, {"viewer", viewerToken}} {
		t.Run(entry.role, func(t *testing.T) {
			w := request("/session", entry.token)
			var session map[string]string
			if err := json.Unmarshal(w.Body.Bytes(), &session); err != nil || w.Code != 200 || session["role"] != entry.role {
				t.Fatalf("session status=%d body=%s", w.Code, w.Body.String())
			}
			w = request("/bookings", entry.token)
			var result struct {
				Items []Booking `json:"items"`
				Limit int       `json:"limit"`
			}
			if err := json.Unmarshal(w.Body.Bytes(), &result); err != nil || w.Code != 200 {
				t.Fatalf("list status=%d body=%s", w.Code, w.Body.String())
			}
			if result.Limit != 50 || len(result.Items) > 50 {
				t.Fatal("unbounded list")
			}
			if entry.role == "member" {
				if len(result.Items) != 2 {
					t.Fatalf("member got %d records", len(result.Items))
				}
				for _, b := range result.Items {
					if b.UserID != owner {
						t.Fatal("member read another user's booking")
					}
				}
			} else {
				found := false
				for _, b := range result.Items {
					if b.UserID == other {
						found = true
					}
				}
				if !found {
					t.Fatal("global read role cannot see other booking")
				}
			}
		})
	}
}
