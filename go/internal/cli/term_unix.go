// Copyright (c) 2026 SUSE LLC. All rights reserved.
//
// This file is part of cloud-metadata. cloud-metadata provides one command
// and one Python API that return the same standard instance metadata on every
// supported public cloud.
//
// This program is free software: you can redistribute it and/or modify
// it under the terms of the GNU General Public License as published by
// the Free Software Foundation, either version 3 of the License, or
// (at your option) any later version.
//
// This program is distributed in the hope that it will be useful,
// but WITHOUT ANY WARRANTY; without even the implied warranty of
// MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
// GNU General Public License for more details.
//
// You should have received a copy of the GNU General Public License
// along with this program.  If not, see <http://www.gnu.org/licenses/>.

//go:build unix

package cli

import (
	"syscall"
	"unsafe"
)

// stdoutColumns is the width of the terminal on stdout, or 0 if stdout is not a
// terminal.
func stdoutColumns() int {
	var size struct{ rows, columns, x, y uint16 }
	_, _, errno := syscall.Syscall(syscall.SYS_IOCTL, 1, syscall.TIOCGWINSZ, uintptr(unsafe.Pointer(&size)))
	if errno != 0 {
		return 0
	}
	return int(size.columns)
}
