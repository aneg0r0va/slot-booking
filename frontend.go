package main

import (
	"context"
	"embed"
	"io/fs"
	"log"
	"net/http"
	"time"
)

//go:embed frontend/index.html frontend/app.js frontend/style.css
var frontendFiles embed.FS

func serveFrontend(w http.ResponseWriter, r *http.Request) {
	paths := map[string]string{
		"/":             "frontend/index.html",
		"/ui/app.js":    "frontend/app.js",
		"/ui/style.css": "frontend/style.css",
	}
	name, ok := paths[r.URL.Path]
	if !ok {
		http.NotFound(w, r)
		return
	}
	data, err := fs.ReadFile(frontendFiles, name)
	if err != nil {
		http.Error(w, "interface unavailable", http.StatusInternalServerError)
		return
	}
	w.Header().Set("Content-Security-Policy", "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self' data:; base-uri 'none'; frame-ancestors 'none'; form-action 'none'")
	w.Header().Set("X-Content-Type-Options", "nosniff")
	w.Header().Set("Referrer-Policy", "no-referrer")
	w.Header().Set("Cross-Origin-Opener-Policy", "same-origin")
	w.Header().Set("Cache-Control", "no-store")
	switch name {
	case "frontend/app.js":
		w.Header().Set("Content-Type", "text/javascript; charset=utf-8")
	case "frontend/style.css":
		w.Header().Set("Content-Type", "text/css; charset=utf-8")
	default:
		w.Header().Set("Content-Type", "text/html; charset=utf-8")
	}
	if r.Method != http.MethodHead {
		_, _ = w.Write(data)
	}
}

func (h *Handler) sessionInfo(w http.ResponseWriter, r *http.Request) {
	p := requestPrincipal(r)
	if h.security == nil || p.id == "" {
		writeError(w, http.StatusServiceUnavailable, "включите защищенный режим приложения")
		return
	}
	w.Header().Set("Cache-Control", "no-store")
	writeJSON(w, http.StatusOK, map[string]string{"id": p.id, "role": p.role})
}

const bookingListSQL = `SELECT ` + columns + ` FROM bookings
	WHERE ($1 = '' OR user_id = $1)
	ORDER BY created_at DESC, id DESC LIMIT 50`

func (h *Handler) listBookings(w http.ResponseWriter, r *http.Request) {
	p := requestPrincipal(r)
	if h.security == nil || p.id == "" {
		writeError(w, http.StatusServiceUnavailable, "включите защищенный режим приложения")
		return
	}
	ctx, cancel := context.WithTimeout(r.Context(), 5*time.Second)
	defer cancel()
	// Preserve existing roles: members see their bookings; admin/viewer can read all.
	rows, err := h.store.pool.Query(ctx, bookingListSQL, p.bookingOwner())
	if err != nil {
		log.Printf("list bookings: %v", err)
		writeError(w, http.StatusInternalServerError, "internal error")
		return
	}
	defer rows.Close()
	items := make([]Booking, 0)
	for rows.Next() {
		booking, err := scan(rows)
		if err != nil {
			log.Printf("list booking row: %v", err)
			writeError(w, http.StatusInternalServerError, "internal error")
			return
		}
		items = append(items, booking)
	}
	if err := rows.Err(); err != nil {
		log.Printf("list booking rows: %v", err)
		writeError(w, http.StatusInternalServerError, "internal error")
		return
	}
	w.Header().Set("Cache-Control", "no-store")
	writeJSON(w, http.StatusOK, map[string]any{"items": items, "limit": 50})
}
