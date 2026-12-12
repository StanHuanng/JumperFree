#pragma once
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
bool fast_active(void);
bool fast_expired(void);
bool fast_accept(char *line, size_t *length);
void fast_reply(const uint8_t *line, size_t length);
