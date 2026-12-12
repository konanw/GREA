// Package streamframe implements the gateway's length-prefixed TCP framing.
package streamframe

import (
	"encoding/binary"
	"errors"
	"io"
	"math"
)

var ErrTooLarge = errors.New("frame too large")
var errEmpty = errors.New("empty frame")

// Read checks the length before allocating or reading the body.
func Read(r io.Reader, max int64) ([]byte, error) {
	var prefix [4]byte
	if _, err := io.ReadFull(r, prefix[:]); err != nil {
		return nil, err
	}
	n := binary.BigEndian.Uint32(prefix[:])
	if n == 0 {
		return nil, errEmpty
	}
	if int64(n) > max || uint64(n) > math.MaxInt {
		return nil, ErrTooLarge
	}
	payload := make([]byte, int(n))
	if _, err := io.ReadFull(r, payload); err != nil {
		return nil, err
	}
	return payload, nil
}

func Write(w io.Writer, payload []byte) error {
	if len(payload) == 0 {
		return errEmpty
	}
	if uint64(len(payload)) > math.MaxUint32 {
		return ErrTooLarge
	}
	var prefix [4]byte
	binary.BigEndian.PutUint32(prefix[:], uint32(len(payload)))
	if err := write(w, prefix[:]); err != nil {
		return err
	}
	return write(w, payload)
}

func write(w io.Writer, data []byte) error {
	n, err := w.Write(data)
	if err == nil && n != len(data) {
		return io.ErrShortWrite
	}
	return err
}
