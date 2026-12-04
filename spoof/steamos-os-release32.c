// SPDX-License-Identifier: GPL-2.0+
//
// 32-bit build of the /etc/os-release shim. Steam's main client is a
// 32-bit process, so the 64-bit library is silently ignored there and
// the SteamOS identification gate never passes.
//
// This file deliberately includes no libc headers and is built with
// -nostdlib: image-based distros rarely have glibc-devel.i686 installed,
// but gcc's -m32 target and the 32-bit runtime libc are present because
// Steam itself needs them. All types/constants used here are fixed by
// the i386 ABI (mode_t is unsigned int, O_CREAT is 0100).

typedef struct _IO_FILE FILE;

static const char *spoofed_path = "/opt/steamos-wled/spoof/os-release";

extern void *dlsym(void *handle, const char *symbol);

#define RTLD_NEXT ((void *) -1L)
#define O_CREAT 0100

static int is_etc_os_release(const char *path)
{
	return path && path[0] == '/' &&
		__builtin_strcmp(path, "/etc/os-release") == 0;
}

int open(const char *path, int flags, ...)
{
	static int (*real_open)(const char *, int, ...);
	unsigned int mode = 0;
	__builtin_va_list ap;

	if (!real_open)
		real_open = dlsym(RTLD_NEXT, "open");
	path = is_etc_os_release(path) ? spoofed_path : path;
	if (flags & O_CREAT) {
		__builtin_va_start(ap, flags);
		mode = __builtin_va_arg(ap, unsigned int);
		__builtin_va_end(ap);
		return real_open(path, flags, mode);
	}
	return real_open(path, flags);
}

FILE *fopen(const char *path, const char *mode)
{
	static FILE *(*real_fopen)(const char *, const char *);

	if (!real_fopen)
		real_fopen = dlsym(RTLD_NEXT, "fopen");
	return real_fopen(is_etc_os_release(path) ? spoofed_path : path, mode);
}

int open64(const char *path, int flags, ...)
{
	static int (*real_open64)(const char *, int, ...);
	unsigned int mode = 0;
	__builtin_va_list ap;

	if (!real_open64)
		real_open64 = dlsym(RTLD_NEXT, "open64");
	path = is_etc_os_release(path) ? spoofed_path : path;
	if (flags & O_CREAT) {
		__builtin_va_start(ap, flags);
		mode = __builtin_va_arg(ap, unsigned int);
		__builtin_va_end(ap);
		return real_open64(path, flags, mode);
	}
	return real_open64(path, flags);
}

FILE *fopen64(const char *path, const char *mode)
{
	static FILE *(*real_fopen64)(const char *, const char *);

	if (!real_fopen64)
		real_fopen64 = dlsym(RTLD_NEXT, "fopen64");
	return real_fopen64(is_etc_os_release(path) ? spoofed_path : path, mode);
}
