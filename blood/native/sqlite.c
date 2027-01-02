/* Thin SQLite and OpenSSL scrypt bindings; schema and account policy are Blood. */
#include <sqlite3.h>
#include <openssl/evp.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <limits.h>
static sqlite3 *db(uint64_t h) { return (sqlite3*)(uintptr_t)h; }
static sqlite3_stmt *stmt(uint64_t h) { return (sqlite3_stmt*)(uintptr_t)h; }
uint64_t mesh_db_open(const uint8_t *path, size_t n) {
    if (!path || n == 0 || n > 32768 || memchr(path, 0, n)) return 0;
    char *name = malloc(n + 1);
    if (!name) return 0;
    memcpy(name, path, n); name[n] = 0;
    sqlite3 *out = NULL;
    int rc = sqlite3_open_v2(name, &out, SQLITE_OPEN_READWRITE | SQLITE_OPEN_CREATE, NULL);
    free(name);
    if (rc != SQLITE_OK || sqlite3_busy_timeout(out, 5000) != SQLITE_OK) {
        sqlite3_close(out); return 0;
    }
    return (uint64_t)(uintptr_t)out;
}
void mesh_db_close(uint64_t h) { sqlite3_close(db(h)); }
uint64_t mesh_db_prepare(uint64_t h, const uint8_t *sql, size_t n) {
    sqlite3_stmt *out = NULL;
    if (n > INT_MAX || sqlite3_prepare_v2(db(h), (const char*)sql, (int)n, &out, NULL) != SQLITE_OK) {
        sqlite3_finalize(out); return 0;
    }
    return (uint64_t)(uintptr_t)out;
}
void mesh_db_finalize(uint64_t h) { sqlite3_finalize(stmt(h)); }
int32_t mesh_db_text(uint64_t h, int32_t i, const uint8_t *data, size_t n) {
    return n <= INT_MAX ? sqlite3_bind_text(stmt(h), i, (const char*)data, (int)n, SQLITE_TRANSIENT) : SQLITE_TOOBIG;
}
int32_t mesh_db_blob(uint64_t h, int32_t i, const uint8_t *data, size_t n) {
    return n <= INT_MAX ? sqlite3_bind_blob(stmt(h), i, data, (int)n, SQLITE_TRANSIENT) : SQLITE_TOOBIG;
}
int32_t mesh_db_step(uint64_t h) { return sqlite3_step(stmt(h)); }
int32_t mesh_db_column(uint64_t h, int32_t i, uint8_t *out, size_t n) {
    const void *data = sqlite3_column_blob(stmt(h), i);
    int actual = sqlite3_column_bytes(stmt(h), i);
    if (actual < 0 || (size_t)actual > n || (!data && actual)) return -1;
    if (actual) memcpy(out, data, (size_t)actual);
    return actual;
}
int32_t mesh_scrypt(const uint8_t *password, size_t n, const uint8_t *salt, size_t salt_n, uint8_t *out, size_t out_n) {
    if (salt_n != 16 || out_n != 64) return -1;
    return EVP_PBE_scrypt((const char*)password, n, salt, salt_n, 32768, 8, 1, 64 * 1024 * 1024, out, out_n) == 1 ? 0 : -1;
}
