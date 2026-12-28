// SPDX-License-Identifier: GPL-2.0-or-later
// A window for an enigma2 that draws with OpenGL ES on a Vu+ receiver. There the
// library libvupl gives it a window on the graphics chip. Here Mesa draws, without
// any chip, and every finished picture goes to the pretended screen of screen.c.
//
// Load this before the EGL and OpenGL ES of Mesa, and both before enigma2. Like the
// chip of these receivers it has OpenGL ES 2 only, and it does not keep the picture
// after showing it.

#define _GNU_SOURCE
#include <EGL/egl.h>
#include <EGL/eglext.h>
#include <GLES2/gl2.h>
#include <dlfcn.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <unistd.h>

#include "screen.h"

#define NEXT(name) ((typeof(&name))dlsym(RTLD_NEXT, #name))
#define SUCCESS 1  // vuInitSuccess

// enigma2 looks in the window itself: at the size, how it is mixed with the video
// (from word 7), and whether this is the layout that it knows (word 21).
static uint32_t window[32] = {
	[7] = 3, 5, 0, 7, 6, 0, 0, [21] = 0xabba601d,
};
static int handle;

int VUGLES_InitPlatformAndDefaultDisplay(const char *name, float *aspect, uint32_t width,
					 uint32_t height)
{
	window[0] = width;
	window[1] = height;
	*aspect = (float)width / height;
	return SUCCESS;
}

void VUGLES_TermPlatform(void) {}
void VUGLES_RegisterDisplayPlatform(void **result) { *result = &handle; }
void VUGLES_UnregisterDisplayPlatform(void *ignored) {}
void VUGLES_GetDefaultNativeWindowInfo(void *ignored) {}
void *VUGLES_CreateNativeWindow(const void *ignored) { return window; }
void VUGLES_DestroyNativeWindow(void *ignored) {}
int VUGLES_GetClientID(void *ignored) { return 1; }
void VUGLES_SetVisible(int ignored, int visible) {}

EGLDisplay eglGetDisplay(EGLNativeDisplayType ignored)
{
	return NEXT(eglGetPlatformDisplay)(EGL_PLATFORM_SURFACELESS_MESA, EGL_DEFAULT_DISPLAY, NULL);
}

EGLBoolean eglChooseConfig(EGLDisplay display, const EGLint *wanted, EGLConfig *configs,
			   EGLint size, EGLint *count)
{
	EGLint list[64];
	int at = 0;

	for (; wanted[at] != EGL_NONE && at < 60; at += 2) {
		list[at] = wanted[at];
		list[at + 1] = wanted[at + 1];
		if ((wanted[at] == EGL_SURFACE_TYPE && wanted[at + 1] & EGL_SWAP_BEHAVIOR_PRESERVED_BIT) ||
		    (wanted[at] == EGL_RENDERABLE_TYPE && wanted[at + 1] & EGL_OPENGL_ES3_BIT)) {
			*count = 0;
			return EGL_TRUE;
		}
		if (wanted[at] == EGL_SURFACE_TYPE)
			list[at + 1] = EGL_PBUFFER_BIT;
	}
	list[at] = EGL_NONE;
	return NEXT(eglChooseConfig)(display, list, configs, size, count);
}

EGLSurface eglCreateWindowSurface(EGLDisplay display, EGLConfig config, EGLNativeWindowType on,
				  const EGLint *ignored)
{
	const EGLint size[] = {EGL_WIDTH, window[0], EGL_HEIGHT, window[1], EGL_NONE};

	return NEXT(eglCreatePbufferSurface)(display, config, size);
}

EGLBoolean eglSurfaceAttrib(EGLDisplay display, EGLSurface surface, EGLint name, EGLint value)
{
	if (name == EGL_SWAP_BEHAVIOR && value == EGL_BUFFER_PRESERVED)
		return EGL_FALSE;
	return NEXT(eglSurfaceAttrib)(display, surface, name, value);
}

static void show(uint32_t width, uint32_t height)
{
	static uint8_t *memory;
	static int fd = -1;
	size_t size = (size_t)width * height * 4;
	struct shown shown = {MAGIC, width, height, width * 4, 0};
	uint8_t *pixels = size && size <= MEMORY ? malloc(size) : NULL;

	if (!memory && (fd = open(SCREEN, O_RDWR | O_CLOEXEC)) >= 0) {
		memory = mmap(NULL, MEMORY, PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
		if (memory == MAP_FAILED)
			memory = NULL;
	}
	if (!memory || !pixels) {
		fputs("dvb-testfarm: cannot show the picture\n", stderr);
		free(pixels);
		return;
	}
	NEXT(glReadPixels)(0, 0, width, height, GL_RGBA, GL_UNSIGNED_BYTE, pixels);
	// The first row is the lowest one. The colours are multiplied by their opacity
	// already, so they are what a black television shows.
	for (uint32_t y = 0; y < height; y++) {
		const uint8_t *from = pixels + (size_t)(height - 1 - y) * width * 4;
		uint8_t *to = memory + (size_t)y * width * 4;
		for (uint32_t x = 0; x < width; x++, from += 4, to += 4) {
			to[0] = from[2];
			to[1] = from[1];
			to[2] = from[0];
			to[3] = 255;
		}
	}
	free(pixels);
	if (pwrite(fd, &shown, sizeof(shown), MEMORY) < 0)
		perror("dvb-testfarm: " SCREEN);
}

EGLBoolean eglSwapBuffers(EGLDisplay display, EGLSurface surface)
{
	EGLint width = 0, height = 0, drawing = 0;

	NEXT(eglQuerySurface)(display, surface, EGL_WIDTH, &width);
	NEXT(eglQuerySurface)(display, surface, EGL_HEIGHT, &height);
	NEXT(glGetIntegerv)(GL_FRAMEBUFFER_BINDING, &drawing);
	NEXT(glBindFramebuffer)(GL_FRAMEBUFFER, 0);
	show(width, height);
	NEXT(glBindFramebuffer)(GL_FRAMEBUFFER, drawing);
	return NEXT(eglSwapBuffers)(display, surface);
}
