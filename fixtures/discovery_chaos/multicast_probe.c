#include <arpa/inet.h>
#include <poll.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <unistd.h>

static const char group[] = "239.255.77.77";

static struct in_addr address(const char *text) {
    struct in_addr ip;
    if (inet_pton(AF_INET, text, &ip) != 1) {
        exit(3);
    }
    return ip;
}

static void require(int status) {
    if (status < 0) {
        perror("probe");
        exit(2);
    }
}

static void send_message(int fd, const char *ip, const char *message) {
    struct sockaddr_in peer = {
        .sin_family = AF_INET, .sin_port = htons(38179), .sin_addr = address(ip)
    };
    require(sendto(fd, message, strlen(message), 0, (struct sockaddr *)&peer, sizeof peer));
}

static void receive_messages(int fd, const char *interface) {
    struct sockaddr_in local = { .sin_family = AF_INET, .sin_port = htons(38179) };
    require(bind(fd, (struct sockaddr *)&local, sizeof local));
    struct ip_mreq membership = {
        .imr_multiaddr = address(group), .imr_interface = address(interface)
    };
    require(setsockopt(fd, IPPROTO_IP, IP_ADD_MEMBERSHIP, &membership, sizeof membership));
    int zero = 0;
    require(setsockopt(fd, IPPROTO_IP, IP_MULTICAST_ALL, &zero, sizeof zero));
    puts("ready");
    fflush(stdout);

    bool unicast = false;
    bool multicast = false;
    for (int attempt = 0; attempt < 18 && !(unicast && multicast); attempt++) {
        struct pollfd event = { .fd = fd, .events = POLLIN };
        int ready = poll(&event, 1, 200);
        require(ready);
        if (!ready) {
            continue;
        }
        char data[64] = {0};
        require(recv(fd, data, sizeof data - 1, 0));
        unicast |= strcmp(data, "roslens-control-unicast") == 0;
        multicast |= strcmp(data, "roslens-control-multicast") == 0;
    }
    printf("{\"unicast\":%s,\"multicast\":%s}\n",
        unicast ? "true" : "false", multicast ? "true" : "false");
}

int main(int argc, char **argv) {
    if (argc == 2 && strcmp(argv[1], "hold") == 0) {
        sleep(75);
        return 0;
    }
    if (argc != 3 && argc != 4) {
        return 3;
    }
    int fd = socket(AF_INET, SOCK_DGRAM, 0);
    require(fd);
    if (argc == 3 && strcmp(argv[1], "rx") == 0) {
        receive_messages(fd, argv[2]);
    } else if (argc == 4 && strcmp(argv[1], "tx") == 0) {
        struct in_addr interface = address(argv[2]);
        unsigned char ttl = 1;
        require(setsockopt(fd, IPPROTO_IP, IP_MULTICAST_IF, &interface, sizeof interface));
        require(setsockopt(fd, IPPROTO_IP, IP_MULTICAST_TTL, &ttl, sizeof ttl));
        for (int attempt = 0; attempt < 3; attempt++) {
            send_message(fd, argv[3], "roslens-control-unicast");
            send_message(fd, group, "roslens-control-multicast");
            usleep(75000);
        }
    } else {
        return 3;
    }
    close(fd);
    return 0;
}
