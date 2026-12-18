package main

import (
	"crypto/tls"
	"crypto/x509"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
)

func TestACL(t *testing.T) {
	s, err := newSecurity(nil, strings.Repeat("a", 64), "127.0.0.0/8,::1/128", "127.0.0.2/32")
	if err != nil {
		t.Fatal(err)
	}
	h := s.acl(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		w.WriteHeader(http.StatusNoContent)
	}))
	for _, test := range []struct {
		name, path string
		ips        []string
		trusted    bool
		want       int
	}{
		{"trusted loopback", "/", []string{"127.0.0.1"}, true, 204},
		{"untrusted proxy", "/", []string{"127.0.0.1"}, false, 403},
		{"deny takes priority", "/", []string{"127.0.0.2"}, true, 403},
		{"IPv6 loopback", "/", []string{"::1"}, true, 204},
		{"IPv4 mapped IPv6", "/", []string{"::ffff:127.0.0.1"}, true, 204},
		{"other network", "/", []string{"10.0.0.1"}, true, 403},
		{"duplicate header", "/", []string{"127.0.0.1", "127.0.0.2"}, true, 403},
		{"missing header", "/", nil, true, 403},
		{"HAProxy health probe", "/health", nil, true, 204},
		{"external health request", "/health", []string{"10.0.0.1"}, true, 403},
	} {
		t.Run(test.name, func(t *testing.T) {
			r := httptest.NewRequest(http.MethodGet, test.path, nil)
			for _, ip := range test.ips {
				r.Header.Add(clientIPHeader, ip)
			}
			if test.trusted {
				r.TLS = &tls.ConnectionState{VerifiedChains: [][]*x509.Certificate{{}}}
			}
			w := httptest.NewRecorder()
			h.ServeHTTP(w, r)
			if w.Code != test.want {
				t.Errorf("status=%d, want %d", w.Code, test.want)
			}
		})
	}
}

func TestBootstrapRole(t *testing.T) {
	token := strings.Repeat("a", 64)
	s, err := newSecurity(nil, token, "127.0.0.1/32", "")
	if err != nil {
		t.Fatal(err)
	}
	protected := func(w http.ResponseWriter, _ *http.Request) { w.WriteHeader(http.StatusNoContent) }
	for _, test := range []struct {
		header, role string
		want         int
	}{
		{"", "admin", 401},
		{"Bearer " + token, "admin", 204},
		{"Bearer " + token, "member", 403},
	} {
		r := httptest.NewRequest(http.MethodGet, "/bookings/1", nil)
		r.Header.Set("Authorization", test.header)
		w := httptest.NewRecorder()
		s.require(protected, test.role).ServeHTTP(w, r)
		if w.Code != test.want {
			t.Errorf("role=%s status=%d, want %d", test.role, w.Code, test.want)
		}
	}
}
