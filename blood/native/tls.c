/* Native socket/OpenSSL adapter. Protocol and UI live in Blood. No custom crypto. */
#define _POSIX_C_SOURCE 200809L
#include <openssl/ssl.h>
#include <openssl/x509.h>
#include <openssl/evp.h>
#include <openssl/rand.h>
#include <openssl/bn.h>
#include <stdint.h>
#include <stddef.h>
#include <stdlib.h>
#include <string.h>
#include <stdio.h>
#include <errno.h>
#include <limits.h>

#ifdef _WIN32
#include <winsock2.h>
#include <ws2tcpip.h>
#include <windows.h>
#include <io.h>
typedef SOCKET mesh_socket;
#define BAD_SOCKET INVALID_SOCKET
#define close_socket closesocket
static int sockets_init(void) { WSADATA d; return WSAStartup(MAKEWORD(2,2), &d) == 0; }
static int wait_socket(mesh_socket fd, int timeout_ms) {
    WSAPOLLFD p = {fd, POLLRDNORM, 0};
    return WSAPoll(&p, 1, timeout_ms);
}
static void timeouts(mesh_socket fd, unsigned secs) {
    DWORD ms = secs * 1000;
    setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, (const char*)&ms, sizeof(ms));
    setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, (const char*)&ms, sizeof(ms));
}
#else
#include <sys/socket.h>
#include <netinet/in.h>
#include <arpa/inet.h>
#include <sys/time.h>
#include <poll.h>
#include <unistd.h>
#include <termios.h>
#include <signal.h>
typedef int mesh_socket;
#define BAD_SOCKET (-1)
#define close_socket close
static int sockets_init(void) { signal(SIGPIPE, SIG_IGN); return 1; }
static int wait_socket(mesh_socket fd, int timeout_ms) {
    struct pollfd p = {fd, POLLIN, 0};
    int r;
    do { r = poll(&p, 1, timeout_ms); } while (r < 0 && errno == EINTR);
    return r;
}
static void timeouts(mesh_socket fd, unsigned secs) {
    struct timeval v = { (long)secs, 0 };
    setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &v, sizeof(v));
    setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &v, sizeof(v));
}
#endif

typedef struct { SSL_CTX *ctx; mesh_socket fd; } listener;
typedef struct { SSL_CTX *owned_ctx; SSL *ssl; mesh_socket fd; } connection;
static listener *as_listener(uint64_t h) { return (listener*)(uintptr_t)h; }
static connection *as_connection(uint64_t h) { return (connection*)(uintptr_t)h; }
static uint64_t handle(void *p) { return (uint64_t)(uintptr_t)p; }

static SSL_CTX *tls_context(void) {
    SSL_CTX *ctx = SSL_CTX_new(TLS_method());
    if (!ctx) return NULL;
    if (!SSL_CTX_set_min_proto_version(ctx, TLS1_3_VERSION) ||
        !SSL_CTX_set_max_proto_version(ctx, TLS1_3_VERSION)) {
        SSL_CTX_free(ctx); return NULL;
    }
    SSL_CTX_set_session_cache_mode(ctx, SSL_SESS_CACHE_OFF);
    SSL_CTX_set_num_tickets(ctx, 0);
    return ctx;
}

static int identity(SSL_CTX *ctx, unsigned char fingerprint[32]) {
    EVP_PKEY *key = EVP_PKEY_Q_keygen(NULL, NULL, "EC", "prime256v1");
    X509 *cert = X509_new();
    BIGNUM *bn = BN_new();
    ASN1_INTEGER *serial = NULL;
    int ok = 0;
    unsigned int len = 0;
    if (!key || !cert || !bn || !BN_rand(bn, 159, BN_RAND_TOP_ONE, BN_RAND_BOTTOM_ANY)) goto done;
    serial = BN_to_ASN1_INTEGER(bn, NULL);
    if (!serial || !X509_set_version(cert, 2) || !X509_set_serialNumber(cert, serial) ||
        !X509_gmtime_adj(X509_getm_notBefore(cert), -60) ||
        !X509_gmtime_adj(X509_getm_notAfter(cert), 86400) ||
        !X509_set_pubkey(cert, key)) goto done;
    X509_NAME *subject = X509_get_subject_name(cert);
    if (!subject || !X509_NAME_add_entry_by_txt(subject, "CN", MBSTRING_ASC,
            (const unsigned char*)"Mesh chat", -1, -1, 0) ||
        !X509_set_issuer_name(cert, subject) || X509_sign(cert, key, EVP_sha256()) <= 0 ||
        !SSL_CTX_use_certificate(ctx, cert) || !SSL_CTX_use_PrivateKey(ctx, key) ||
        !SSL_CTX_check_private_key(ctx) ||
        !X509_digest(cert, EVP_sha256(), fingerprint, &len) || len != 32) goto done;
    ok = 1;
done:
    ASN1_INTEGER_free(serial);
    BN_free(bn);
    X509_free(cert);
    EVP_PKEY_free(key);
    return ok;
}

static int addr4(const uint8_t *ip, size_t n, uint16_t port, struct sockaddr_in *addr) {
    char text[INET_ADDRSTRLEN];
    if (!ip || n == 0 || n >= sizeof(text) || memchr(ip, 0, n)) return 0;
    memcpy(text, ip, n); text[n] = 0;
    memset(addr, 0, sizeof(*addr));
    addr->sin_family = AF_INET;
    addr->sin_port = htons(port);
    return inet_pton(AF_INET, text, &addr->sin_addr) == 1;
}

uint64_t mesh_tls_listen(const uint8_t *ip, size_t ip_len, uint16_t port,
                        uint16_t *actual_port, uint8_t *pin, size_t pin_len) {
    struct sockaddr_in addr;
    if (!actual_port || !pin || pin_len != 32 || !sockets_init() ||
        !addr4(ip, ip_len, port, &addr)) return 0;
    listener *l = calloc(1, sizeof(*l));
    if (!l) return 0;
    l->fd = BAD_SOCKET;
    l->ctx = tls_context();
    if (!l->ctx || !identity(l->ctx, pin)) goto fail;
    l->fd = socket(AF_INET, SOCK_STREAM, IPPROTO_TCP);
    if (l->fd == BAD_SOCKET) goto fail;
#ifndef _WIN32
    int yes = 1;
    setsockopt(l->fd, SOL_SOCKET, SO_REUSEADDR, &yes, sizeof(yes));
#endif
    if (bind(l->fd, (struct sockaddr*)&addr, sizeof(addr)) || listen(l->fd, 8)) goto fail;
#ifdef _WIN32
    int n = sizeof(addr);
#else
    socklen_t n = sizeof(addr);
#endif
    if (getsockname(l->fd, (struct sockaddr*)&addr, &n)) goto fail;
    *actual_port = ntohs(addr.sin_port);
    return handle(l);
fail:
    if (l->fd != BAD_SOCKET) close_socket(l->fd);
    SSL_CTX_free(l->ctx); free(l); return 0;
}

void mesh_tls_close_listener(uint64_t h) {
    listener *l = as_listener(h);
    if (l) { close_socket(l->fd); SSL_CTX_free(l->ctx); free(l); }
}

static void connection_free(connection *c, int notify) {
    if (!c) return;
    if (c->ssl && notify) SSL_shutdown(c->ssl);
    SSL_free(c->ssl);
    if (c->fd != BAD_SOCKET) close_socket(c->fd);
    SSL_CTX_free(c->owned_ctx);
    free(c);
}

/* timeout_ms distinguishes no incoming connection from a failed TLS handshake.
   The caller can retry after a rejected peer. */
uint64_t mesh_tls_accept(uint64_t h, int32_t timeout_ms) {
    listener *l = as_listener(h);
    if (!l || wait_socket(l->fd, timeout_ms) <= 0) return 0;
    connection *c = calloc(1, sizeof(*c));
    if (!c) return 0;
    c->fd = accept(l->fd, NULL, NULL);
    if (c->fd == BAD_SOCKET) goto fail;
    timeouts(c->fd, 5);
    c->ssl = SSL_new(l->ctx);
    if (!c->ssl || !SSL_set_fd(c->ssl, (int)c->fd) || SSL_accept(c->ssl) != 1) goto fail;
    return handle(c);
fail:
    connection_free(c, 0); return 0;
}

/* Returns only after certificate fingerprint verification for invite joins.
   A missing pin is allowed only for human-confirmed direct sessions. */
uint64_t mesh_tls_connect(const uint8_t *ip, size_t ip_len, uint16_t port,
                          const uint8_t *pin, size_t pin_len, int32_t *error) {
    struct sockaddr_in addr;
    if (error) *error = 1;
    if (!error || (pin_len != 0 && pin_len != 32) || !sockets_init() ||
        !addr4(ip, ip_len, port, &addr) || !port) return 0;
    connection *c = calloc(1, sizeof(*c));
    if (!c) return 0;
    c->fd = BAD_SOCKET;
    c->owned_ctx = tls_context();
    if (!c->owned_ctx) goto fail;
    /* The shared-invite pin or human TLS channel binding authenticates the peer. */
    SSL_CTX_set_verify(c->owned_ctx, SSL_VERIFY_NONE, NULL);
    c->fd = socket(AF_INET, SOCK_STREAM, IPPROTO_TCP);
    if (c->fd == BAD_SOCKET) goto fail;
    timeouts(c->fd, 5);
    if (connect(c->fd, (struct sockaddr*)&addr, sizeof(addr))) goto fail;
    c->ssl = SSL_new(c->owned_ctx);
    if (!c->ssl || !SSL_set_fd(c->ssl, (int)c->fd) || SSL_connect(c->ssl) != 1) goto fail;
    X509 *cert = SSL_get1_peer_certificate(c->ssl);
    unsigned char digest[32];
    unsigned int n = 0;
    int ok = cert && X509_digest(cert, EVP_sha256(), digest, &n) && n == 32;
    X509_free(cert);
    if (!ok || (pin_len == 32 && CRYPTO_memcmp(pin, digest, 32))) {
        *error = 2; goto fail;
    }
    *error = 0;
    return handle(c);
fail:
    connection_free(c, 0); return 0;
}

void mesh_tls_close(uint64_t h) { connection_free(as_connection(h), 1); }
void mesh_tls_timeout(uint64_t h, uint32_t seconds) {
    connection *c = as_connection(h); if (c) timeouts(c->fd, seconds);
}

/* Match CPython get_channel_binding("tls-unique") for non-resumed sessions:
   it selects the client Finished, including for TLS 1.3. */
int32_t mesh_tls_binding(uint64_t h, uint8_t *out, size_t n) {
    connection *c = as_connection(h);
    if (!c || n < 64) return -1;
    size_t actual = SSL_is_server(c->ssl) ? SSL_get_peer_finished(c->ssl, out, n)
                                         : SSL_get_finished(c->ssl, out, n);
    return actual && actual <= n ? (int32_t)actual : -1;
}

int32_t mesh_tls_write(uint64_t h, const uint8_t *data, size_t n) {
    connection *c = as_connection(h);
    if (!c || !data || n > 4129) return -1;
    size_t done = 0;
    while (done < n) {
        size_t wrote = 0;
        if (SSL_write_ex(c->ssl, data + done, n - done, &wrote) != 1 || !wrote) return -1;
        done += wrote;
    }
    return 0;
}

int32_t mesh_tls_read_line(uint64_t h, uint8_t *data, size_t cap) {
    connection *c = as_connection(h);
    if (!c || !data || cap < 4097) return -1;
    size_t n = 0;
    while (n < cap) {
        unsigned char b;
        int ret = SSL_read(c->ssl, &b, 1);
        if (ret != 1) return n == 0 ? 0 : -1;
        if (b == '\n') return (int32_t)n + 1;
        data[n++] = b;
    }
    return -1;
}
int32_t mesh_tls_ready(uint64_t h, int32_t timeout_ms) {
    connection *c = as_connection(h);
    if (!c) return -1;
    if (SSL_pending(c->ssl) > 0) return 1;
    return wait_socket(c->fd, timeout_ms);
}

int32_t mesh_stdin_ready(int32_t timeout_ms) {
#ifdef _WIN32
    HANDLE input = GetStdHandle(STD_INPUT_HANDLE);
    if (input == INVALID_HANDLE_VALUE || input == NULL) return -1;
    if (GetFileType(input) == FILE_TYPE_PIPE) {
        DWORD available = 0;
        if (!PeekNamedPipe(input, NULL, 0, NULL, &available, NULL)) return 1;
        if (available) return 1;
        Sleep((DWORD)timeout_ms); return 0;
    }
    DWORD result = WaitForSingleObject(input, (DWORD)timeout_ms);
    return result == WAIT_OBJECT_0 ? 1 : result == WAIT_TIMEOUT ? 0 : -1;
#else
    struct pollfd p = { STDIN_FILENO, POLLIN, 0 };
    int r;
    do { r = poll(&p, 1, timeout_ms); } while (r < 0 && errno == EINTR);
    return r;
#endif
}

/* Read one bounded input line; no stdio readahead, so readiness remains valid.
   Hidden input disables local terminal echo, then restores it on every exit. */
int32_t mesh_stdin_line(uint8_t *out, size_t cap, uint32_t hidden) {
    size_t n = 0;
    int too_long = 0, ended = 0;
#ifdef _WIN32
    HANDLE input = GetStdHandle(STD_INPUT_HANDLE);
    DWORD oldmode = 0;
    int tty = GetConsoleMode(input, &oldmode);
    int restore = hidden && tty && SetConsoleMode(input, oldmode & ~ENABLE_ECHO_INPUT);
    if (hidden && tty && !restore) return -1;
#else
    struct termios oldmode, mode;
    int restore = 0;
    if (hidden && isatty(STDIN_FILENO)) {
        if (tcgetattr(STDIN_FILENO, &oldmode) != 0) return -1;
        mode = oldmode; mode.c_lflag &= (tcflag_t)~ECHO;
        restore = tcsetattr(STDIN_FILENO, TCSANOW, &mode) == 0;
        if (!restore) return -1;
    }
#endif
    for (;;) {
        unsigned char c;
#ifdef _WIN32
        int r = _read(0, &c, 1);
#else
        ssize_t r = read(STDIN_FILENO, &c, 1);
        if (r < 0 && errno == EINTR) continue;
#endif
        if (r <= 0) break;
        if (c == '\n') { ended = 1; break; }
        if (n < cap - 1) out[n++] = c; else too_long = 1;
    }
#ifdef _WIN32
    if (restore) SetConsoleMode(input, oldmode);
#else
    if (restore) tcsetattr(STDIN_FILENO, TCSANOW, &oldmode);
#endif
    if (restore) { fputc('\n', stderr); fflush(stderr); }
    if (too_long) return -1;
    return (int32_t)n + (n || ended ? 1 : 0);
}

int32_t mesh_random(uint8_t *out, size_t n) {
    return n <= INT_MAX && RAND_bytes(out, (int)n) == 1 ? 0 : -1;
}
int32_t mesh_secret_equal(const uint8_t *a, size_t na, const uint8_t *b, size_t nb) {
    return na == nb && CRYPTO_memcmp(a, b, na) == 0;
}
int32_t mesh_sha256(const uint8_t *data, size_t n, uint8_t *out, size_t outn) {
    unsigned int len = 0;
    return outn == 32 && EVP_Digest(data, n, out, &len, EVP_sha256(), NULL) && len == 32 ? 0 : -1;
}
