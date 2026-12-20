// Linux IPv4 UDP probes. Both ends run on the same kernel and monotonic clock.
#include <arpa/inet.h>
#include <endian.h>
#include <poll.h>
#include <signal.h>
#include <sys/socket.h>
#include <time.h>
#include <unistd.h>

#include <algorithm>
#include <array>
#include <cerrno>
#include <charconv>
#include <cstdint>
#include <iostream>
#include <stdexcept>
#include <string>
#include <string_view>
#include <system_error>

namespace {
constexpr uint64_t second = 1'000'000'000;
constexpr uint64_t millisecond = 1'000'000;
constexpr uint64_t magic = 0x5050524f42450001ULL;  // "PPROBE", version 1
// Five big-endian words: magic, run, stream, sequence, send timestamp.
using Packet = std::array<uint64_t, 5>;
static_assert(sizeof(Packet) == 40);
volatile sig_atomic_t stopping = 0;

void stop(int) { stopping = 1; }

[[noreturn]] void fail(const char* operation, int error = errno) {
    throw std::system_error(error, std::generic_category(), operation);
}

template <typename T>
T number(std::string_view input, const char* name, bool allow_zero = false) {
    T value{};
    const auto end = input.data() + input.size();
    const auto result = std::from_chars(input.data(), end, value);
    if (result.ec != std::errc{} || result.ptr != end || (!allow_zero && value == 0)) {
        throw std::invalid_argument(std::string("invalid ") + name);
    }
    return value;
}

uint64_t now_ns() {
    timespec t{};
    if (clock_gettime(CLOCK_MONOTONIC, &t) != 0) fail("clock_gettime");
    return static_cast<uint64_t>(t.tv_sec) * second + t.tv_nsec;
}

void sleep_until(uint64_t deadline) {
    const timespec t{static_cast<time_t>(deadline / second),
                     static_cast<long>(deadline % second)};
    int error;
    do {
        error = clock_nanosleep(CLOCK_MONOTONIC, TIMER_ABSTIME, &t, nullptr);
    } while (error == EINTR);
    if (error != 0) fail("clock_nanosleep", error);
}

sockaddr_in address(const char* ip, uint16_t port) {
    sockaddr_in addr{};
    addr.sin_family = AF_INET;
    addr.sin_port = htons(port);
    if (inet_pton(AF_INET, ip, &addr.sin_addr) != 1) {
        throw std::invalid_argument("invalid IPv4 address");
    }
    return addr;
}

class Socket {
public:
    const int fd;
    explicit Socket(const sockaddr_in& local)
        : fd(socket(AF_INET, SOCK_DGRAM | SOCK_CLOEXEC, 0)) {
        if (fd < 0) fail("socket");
        if (bind(fd, reinterpret_cast<const sockaddr*>(&local), sizeof(local)) != 0) {
            const int error = errno;
            close(fd);
            fail("bind", error);
        }
    }
    Socket(const Socket&) = delete;
    Socket& operator=(const Socket&) = delete;
    ~Socket() { close(fd); }
};

void log_packet(const char* event, uint64_t run, uint64_t stream, uint64_t seq,
                uint64_t sent_ns, uint64_t ns) {
    std::cout << "{\"event\":\"" << event << "\",\"run\":" << run
              << ",\"stream\":" << stream << ",\"seq\":" << seq
              << ",\"sent_ns\":" << sent_ns << ",\"ns\":" << ns << "}" << std::endl;
}

void transmit(char** args) {
    const auto dest = address(args[3], number<uint16_t>(args[4], "port"));
    const auto run = number<uint64_t>(args[5], "run");
    const auto stream = number<uint64_t>(args[6], "stream");
    const auto count = number<uint32_t>(args[7], "count");
    const uint64_t interval = number<uint32_t>(args[8], "interval_us", true) * 1000ULL;
    const Socket sock(address(args[2], 0));
    uint64_t deadline = now_ns();
    for (uint32_t seq = 0; seq < count; ++seq) {
        if (seq && interval) sleep_until(deadline);
        const uint64_t sent = now_ns();
        const Packet packet{htobe64(magic), htobe64(run), htobe64(stream),
                            htobe64(seq), htobe64(sent)};
        const auto bytes = sendto(sock.fd, packet.data(), sizeof(packet), MSG_DONTWAIT,
                                  reinterpret_cast<const sockaddr*>(&dest), sizeof(dest));
        if (bytes < 0) fail("sendto");
        if (bytes != static_cast<ssize_t>(sizeof(packet))) {
            throw std::runtime_error("short UDP send");
        }
        log_packet("sent", run, stream, seq, sent, now_ns());
        deadline += interval;
    }
}

void receive(char** args) {
    const auto port = number<uint16_t>(args[3], "port");
    const auto run = number<uint64_t>(args[4], "run");
    const auto timeout = number<uint32_t>(args[5], "timeout_ms");
    struct sigaction action {};
    action.sa_handler = stop;
    sigemptyset(&action.sa_mask);
    if (sigaction(SIGTERM, &action, nullptr) || sigaction(SIGINT, &action, nullptr)) {
        fail("sigaction");
    }
    const Socket sock(address(args[2], port));
    const uint64_t end = now_ns() + timeout * millisecond;
    std::cout << "{\"event\":\"ready\"}" << std::endl;
    pollfd descriptor{sock.fd, POLLIN, 0};
    while (!stopping) {
        const auto now = now_ns();
        if (now >= end) break;
        // Bound shutdown latency even if a signal arrives just before poll().
        const auto remaining_ms = (end - now + millisecond - 1) / millisecond;
        const int result = poll(&descriptor, 1, std::min<uint64_t>(remaining_ms, 50));
        if (result < 0) {
            if (errno == EINTR) continue;
            fail("poll");
        }
        if (!result) continue;
        if (!(descriptor.revents & POLLIN)) throw std::runtime_error("UDP poll error");
        Packet packet{};
        // MSG_TRUNC returns the full length, including bytes beyond the buffer.
        const auto bytes = recv(sock.fd, packet.data(), sizeof(packet), MSG_TRUNC | MSG_DONTWAIT);
        const int error = errno;
        const auto received = now_ns();
        if (bytes < 0) {
            if (error == EINTR || error == EAGAIN) continue;
            fail("recv", error);
        }
        if (received >= end) break;
        if (bytes != static_cast<ssize_t>(sizeof(packet))) continue;
        for (auto& word : packet) word = be64toh(word);
        const auto [tag, id, stream, seq, sent] = packet;
        if (tag != magic || id != run || !stream || !sent || sent > received) continue;
        log_packet("received", run, stream, seq, sent, received);
    }
}
}  // namespace

int main(int argc, char** argv) {
    try {
        std::cout.exceptions(std::ios::badbit | std::ios::failbit);
        if (argc == 9 && std::string_view(argv[1]) == "send") {
            transmit(argv);
        } else if (argc == 6 && std::string_view(argv[1]) == "recv") {
            receive(argv);
        } else {
            throw std::invalid_argument(
                "usage: probe send BIND_IP DEST_IP PORT RUN STREAM COUNT INTERVAL_US\n"
                "       probe recv BIND_IP PORT RUN TIMEOUT_MS");
        }
    } catch (const std::exception& error) {
        std::cerr << "probe: " << error.what() << '\n';
        return 1;
    }
    return 0;
}
