"""Python process-tree offline guard, automatically imported at interpreter boot.
Kernel network namespace isolation is used separately in acceptance tests.
"""
import ipaddress
import json
import os
import sys
import time


def local(address):
    if isinstance(address, (str, bytes)):
        return True  # AF_UNIX is host-local, not an Internet destination.
    if not isinstance(address, tuple) or not address:
        return False
    host = address[0]
    if host in ('localhost', b'localhost'):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def deny(event, address):
    path = os.environ.get('POKEAGENT_NETWORK_LOG')
    if path:
        try:
            fd = os.open(path, os.O_APPEND | os.O_CREAT | os.O_WRONLY, 0o600)
            os.write(fd, (json.dumps({'time': time.time(), 'pid': os.getpid(),
                                     'event': event, 'address': str(address)})+'\n').encode())
            os.close(fd)
        except OSError:
            pass
    raise PermissionError(f'Offline Pokemon runtime blocked {event} to {address!r}')


def audit(event, args):
    if event in ('socket.connect', 'socket.sendto', 'socket.bind'):
        address = args[-1]
        if not local(address):
            deny(event,address)
    elif event == 'socket.getaddrinfo':
        if not local((args[0],args[1])):
            deny(event,args[0])


if os.environ.get('POKEAGENT_OFFLINE') == '1':
    sys.addaudithook(audit)
