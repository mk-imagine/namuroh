// Package platform is the helper every Go service shares (ADR 0007, ADR 0008):
// the token check, decoding that refuses a body of null, and the error shape.
//
// It lives inside whoami until a second Go service needs it, then moves to
// libs/go (ADR 0012).
package platform
