// Package kernel holds the domain-neutral primitives every other package uses:
// role names, data owners, identifiers, stable error codes and the clock.
package kernel

import (
	"crypto/rand"
	"encoding/hex"
	"time"
)

// Role is one of the six logical services.
type Role string

const (
	Gateway Role = "gateway"
	Login   Role = "login"
	World   Role = "world"
	Game    Role = "game"
	Billing Role = "billing"
	Chat    Role = "chat"
)

// Roles lists every role in dependency order: a role only depends on roles
// listed before it, so this is also the start order of a full stack.
var Roles = []Role{Login, World, Game, Billing, Chat, Gateway}

func (r Role) Valid() bool {
	for _, known := range Roles {
		if r == known {
			return true
		}
	}
	return false
}

// Owner is a data owner. Every owner has its own schema (MySQL database and
// account in production); no role reads another owner's tables.
type Owner string

const (
	LoginData   Owner = "login"
	WorldData   Owner = "world"
	GameData    Owner = "game"
	BillingData Owner = "billing"
	ChatData    Owner = "chat"
)

// OwnerOf returns the data owner of a role. The gateway owns no durable data.
func OwnerOf(r Role) (Owner, bool) {
	switch r {
	case Login:
		return LoginData, true
	case World:
		return WorldData, true
	case Game:
		return GameData, true
	case Billing:
		return BillingData, true
	case Chat:
		return ChatData, true
	}
	return "", false
}

// NewID returns 32 lowercase hex characters from the system CSPRNG.
func NewID() string {
	var b [16]byte
	if _, err := rand.Read(b[:]); err != nil {
		panic("kernel: system random source failed: " + err.Error())
	}
	return hex.EncodeToString(b[:])
}

// ValidID reports whether s has the exact NewID shape. Operation ids, intent
// ids and player ids chosen by clients use this shape.
func ValidID(s string) bool {
	if len(s) != 32 {
		return false
	}
	for i := 0; i < len(s); i++ {
		c := s[i]
		if !(c >= '0' && c <= '9' || c >= 'a' && c <= 'f') {
			return false
		}
	}
	return true
}

// ValidKey bounds identifiers that are not NewID-shaped (SKUs, account keys,
// channel names): non-empty, at most max bytes, printable ASCII without spaces.
func ValidKey(s string, max int) bool {
	if s == "" || len(s) > max {
		return false
	}
	for i := 0; i < len(s); i++ {
		if s[i] <= ' ' || s[i] >= 0x7f {
			return false
		}
	}
	return true
}

// Clock is injected everywhere time matters so tests can control it.
type Clock interface{ Now() time.Time }

type systemClock struct{}

func (systemClock) Now() time.Time { return time.Now() }

// SystemClock is the wall clock.
var SystemClock Clock = systemClock{}

// ClockFunc adapts a function.
type ClockFunc func() time.Time

func (f ClockFunc) Now() time.Time { return f() }
