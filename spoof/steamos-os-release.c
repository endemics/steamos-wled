#define _GNU_SOURCE
#include <dlfcn.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <stdarg.h>
#include <string.h>

static const char *spoofed_path = "/opt/steamos-wled/spoof/os-release";

static int is_etc_os_release(const char *path)
{
	return path && strcmp(path, "/etc/os-release") == 0;
}

int open(const char *path, int flags, ...)
{
	static int (*real_open)(const char *, int, ...) = NULL;
	mode_t mode = 0;
	va_list ap;

	if (!real_open)
		real_open = dlsym(RTLD_NEXT, "open");
	va_start(ap, flags);
	if (flags & O_CREAT)
		mode = va_arg(ap, mode_t);
	va_end(ap);
	path = is_etc_os_release(path) ? spoofed_path : path;
	if (flags & O_CREAT)
		return real_open(path, flags, mode);
	return real_open(path, flags);
}

FILE *fopen(const char *path, const char *mode)
{
	static FILE *(*real_fopen)(const char *, const char *) = NULL;
	if (!real_fopen)
		real_fopen = dlsym(RTLD_NEXT, "fopen");
	return real_fopen(is_etc_os_release(path) ? spoofed_path : path, mode);
}

int open64(const char *path, int flags, ...)
{
	static int (*real_open64)(const char *, int, ...) = NULL;
	mode_t mode = 0;
	va_list ap;

	if (!real_open64)
		real_open64 = dlsym(RTLD_NEXT, "open64");
	va_start(ap, flags);
	if (flags & O_CREAT)
		mode = va_arg(ap, mode_t);
	va_end(ap);
	path = is_etc_os_release(path) ? spoofed_path : path;
	if (flags & O_CREAT)
		return real_open64(path, flags, mode);
	return real_open64(path, flags);
}

FILE *fopen64(const char *path, const char *mode)
{
	static FILE *(*real_fopen64)(const char *, const char *) = NULL;
	if (!real_fopen64)
		real_fopen64 = dlsym(RTLD_NEXT, "fopen64");
	return real_fopen64(is_etc_os_release(path) ? spoofed_path : path, mode);
}
