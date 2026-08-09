# RakNet client used by the Bedrock protocol.
#
# Supports handshakes and reliable ordered delivery. Congestion control, adaptive
# resend timing, and other reliability modes are not implemented.
import asyncio
import os
import struct
import time

RAKNET_MAGIC = bytes([
    0x00, 0xFF, 0xFF, 0x00, 0xFE, 0xFE, 0xFE, 0xFE,
    0xFD, 0xFD, 0xFD, 0xFD, 0x12, 0x34, 0x56, 0x78,
])

ID_CONNECTED_PING = 0x00
ID_UNCONNECTED_PING = 0x01
ID_CONNECTED_PONG = 0x03
ID_OPEN_CONNECTION_REQUEST_1 = 0x05
ID_OPEN_CONNECTION_REPLY_1 = 0x06
ID_OPEN_CONNECTION_REQUEST_2 = 0x07
ID_OPEN_CONNECTION_REPLY_2 = 0x08
ID_CONNECTION_REQUEST = 0x09
ID_CONNECTION_REQUEST_ACCEPTED = 0x10
ID_NEW_INCOMING_CONNECTION = 0x13
ID_DISCONNECTION_NOTIFICATION = 0x15
ID_INCOMPATIBLE_PROTOCOL_VERSION = 0x19
ID_UNCONNECTED_PONG = 0x1C

RELIABLE_ORDERED = 3

_DATAGRAM_FLAG_VALID = 0x80
_DATAGRAM_FLAG_ACK = 0x40
_DATAGRAM_FLAG_NAK = 0x20

_RESEND_TIMEOUT = 1.5
_MAX_DATAGRAMS_PER_TICK = 64
_MTU = 1400
_HEADER_ROOM = 60  # datagram header + one encapsulated-packet header, conservative


class RakNetTimeout(Exception):
    pass


def _u24le(value):
    return struct.pack('<I', value)[:3]


def _read_u24le(buf, offset):
    return buf[offset] | (buf[offset + 1] << 8) | (buf[offset + 2] << 16)


def _write_addr(buf, ip='0.0.0.0', port=0):
    parts = [int(p) for p in ip.split('.')] if ':' not in ip else [127, 0, 0, 1]
    buf.append(4)  # IPv4
    for p in parts:
        buf.append(p & 0xFF)
    buf += struct.pack('>H', port)


class _EncapsulatedPacket:
    __slots__ = ('reliability', 'message_index', 'order_index',
                 'split_id', 'split_count', 'split_index', 'payload')

    def __init__(self, payload, message_index=0, order_index=0,
                 split_id=None, split_count=0, split_index=0, reliability=RELIABLE_ORDERED):
        self.payload = payload
        self.message_index = message_index
        self.order_index = order_index
        self.split_id = split_id
        self.split_count = split_count
        self.split_index = split_index
        self.reliability = reliability

    def encode(self):
        is_split = self.split_id is not None
        flags = (self.reliability << 5) | (0x10 if is_split else 0)
        out = bytearray([flags])
        bit_length = len(self.payload) * 8
        out += struct.pack('>H', bit_length)
        out += _u24le(self.message_index)
        out += _u24le(self.order_index)
        out.append(0)  # order channel
        if is_split:
            out += struct.pack('>H', self.split_count)
            out += struct.pack('>H', self.split_id)
            out += struct.pack('>H', self.split_index)
        out += self.payload
        return bytes(out)

    @classmethod
    def decode(cls, buf, offset):
        flags = buf[offset]
        reliability = (flags >> 5) & 0x07
        is_split = bool(flags & 0x10)
        cursor = offset + 1
        bit_length = struct.unpack_from('>H', buf, cursor)[0]
        cursor += 2
        byte_length = (bit_length + 7) // 8
        message_index = order_index = 0
        if reliability in (2, 3, 4):  # reliable variants carry a message index
            message_index = _read_u24le(buf, cursor)
            cursor += 3
        if reliability in (1, 3, 4):  # ordered/sequenced variants carry an order index
            order_index = _read_u24le(buf, cursor)
            cursor += 3
            cursor += 1  # order channel
        split_id = split_count = split_index = None
        if is_split:
            split_count = struct.unpack_from('>H', buf, cursor)[0]
            cursor += 2
            split_id = struct.unpack_from('>H', buf, cursor)[0]
            cursor += 2
            split_index = struct.unpack_from('>H', buf, cursor)[0]
            cursor += 2
        payload = bytes(buf[cursor:cursor + byte_length])
        cursor += byte_length
        pkt = cls(payload, message_index, order_index, split_id, split_count or 0,
                   split_index or 0, reliability)
        return pkt, cursor


def _encode_ack_ranges(sequence_numbers):
    """u16 range-count + per-range (bool single, u24 start[, u24 end])."""
    ordered = sorted(sequence_numbers)
    ranges = []
    for n in ordered:
        if ranges and n == ranges[-1][1] + 1:
            ranges[-1][1] = n
        else:
            ranges.append([n, n])
    out = bytearray()
    out += struct.pack('>H', len(ranges))
    for start, end in ranges:
        if start == end:
            out.append(1)
            out += _u24le(start)
        else:
            out.append(0)
            out += _u24le(start)
            out += _u24le(end)
    return bytes(out)


def _decode_ack_ranges(buf, offset):
    count = struct.unpack_from('>H', buf, offset)[0]
    cursor = offset + 2
    seqs = []
    for _ in range(count):
        single = buf[cursor]
        cursor += 1
        start = _read_u24le(buf, cursor)
        cursor += 3
        if single:
            seqs.append(start)
        else:
            end = _read_u24le(buf, cursor)
            cursor += 3
            seqs.extend(range(start, end + 1))
    return seqs, cursor


class RakNetClient:
    """Minimal RakNet client session. Mirrors the subset of bedrock-protocol's
    RakClient interface that pyflayer's bedrock Client needs: onConnected,
    onCloseConnection, onEncapsulated callbacks; connect()/close()/send_reliable()/ping().
    """

    def __init__(self, host, port, protocol_version=11):
        self.host = host
        self.port = port
        self.protocol_version = protocol_version
        self.guid = int.from_bytes(os.urandom(8), 'big') & 0x7FFFFFFFFFFFFFFF
        self.connected = False
        self.mtu = _MTU

        self.onConnected = lambda: None
        self.onCloseConnection = lambda reason=None: None
        self.onEncapsulated = lambda buffer, address: None

        self._transport = None
        self._loop = None
        self._addr = None

        self._next_sequence = 0
        self._next_message_index = 0
        self._next_order_index = 0
        self._next_split_id = 0

        self._send_queue = []  # list[_EncapsulatedPacket] pending in the current tick
        self._unacked = {}  # sequence -> (sent_time, [_EncapsulatedPacket, ...])
        self._pending_acks = set()
        self._pending_naks = set()
        self._highest_seq_seen = -1

        self._received_order_index = 0
        self._out_of_order = {}
        self._split_parts = {}  # split_id -> {index: payload}

        self._connect_fut = None
        self._tick_task = None
        self._pong_waiters = []

    # transport plumbing
    class _Protocol(asyncio.DatagramProtocol):
        def __init__(self, owner):
            self.owner = owner

        def datagram_received(self, data, addr):
            self.owner._on_datagram(data)

        def error_received(self, exc):
            pass

    async def _open_socket(self):
        self._loop = asyncio.get_running_loop()
        infos = await self._loop.getaddrinfo(self.host, self.port, type=1)  # SOCK_DGRAM
        family, _, _, _, sockaddr = infos[0]
        self._addr = sockaddr
        self._transport, _ = await self._loop.create_datagram_endpoint(
            lambda: RakNetClient._Protocol(self), remote_addr=sockaddr, family=family)

    def _send_raw(self, data):
        if self._transport is not None:
            self._transport.sendto(data)

    # offline (unconnected) handshake
    async def ping(self, timeout=1000):
        await self._open_socket()
        fut = self._loop.create_future()
        self._pong_waiters.append(fut)
        payload = bytearray([ID_UNCONNECTED_PING])
        payload += struct.pack('>Q', int(time.monotonic() * 1000) & 0xFFFFFFFFFFFFFFFF)
        payload += RAKNET_MAGIC
        payload += struct.pack('>Q', self.guid)
        self._send_raw(bytes(payload))
        try:
            return await asyncio.wait_for(fut, timeout / 1000)
        except asyncio.TimeoutError:
            raise RakNetTimeout('Ping timed out')
        finally:
            self._transport.close()
            self._transport = None

    async def connect(self, timeout=9.0):
        if self._transport is None:
            await self._open_socket()
        self._connect_fut = self._loop.create_future()
        await self._handshake_open_connection(timeout)
        await asyncio.wait_for(self._connect_fut, timeout)

    async def _handshake_open_connection(self, timeout):
        # OPEN_CONNECTION_REQUEST_1: probe MTU by padding to a candidate size, falling
        # back to smaller sizes if the server never answers (some servers/NATs drop
        # oversized probes).
        for mtu_guess in (1492, 1200, 576):
            req1 = bytearray([ID_OPEN_CONNECTION_REQUEST_1])
            req1 += RAKNET_MAGIC
            req1.append(self.protocol_version)
            req1 += bytes(mtu_guess - len(req1) - 28)  # padding, minus IP header slack
            self._send_raw(bytes(req1))
            reply = await self._wait_for_offline_reply(ID_OPEN_CONNECTION_REPLY_1, 1.0)
            if reply is not None:
                break
        else:
            raise RakNetTimeout('No response to OPEN_CONNECTION_REQUEST_1')

        server_guid, use_security, mtu = struct.unpack_from(
            '>QBH', reply, 1 + len(RAKNET_MAGIC))
        self.mtu = min(mtu, _MTU)
        self._server_guid = server_guid

        req2 = bytearray([ID_OPEN_CONNECTION_REQUEST_2])
        req2 += RAKNET_MAGIC
        _write_addr(req2, self.host if _looks_like_ipv4(self.host) else '0.0.0.0', self.port)
        req2 += struct.pack('>H', self.mtu)
        req2 += struct.pack('>Q', self.guid)
        self._send_raw(bytes(req2))
        reply2 = await self._wait_for_offline_reply(ID_OPEN_CONNECTION_REPLY_2, timeout)
        if reply2 is None:
            raise RakNetTimeout('No response to OPEN_CONNECTION_REQUEST_2')

        self.connected = True
        self._tick_task = self._loop.create_task(self._tick_loop())
        self._send_connection_request()

    async def _wait_for_offline_reply(self, expected_id, timeout):
        fut = self._loop.create_future()
        self._offline_wait = (expected_id, fut)
        try:
            return await asyncio.wait_for(fut, timeout)
        except asyncio.TimeoutError:
            return None
        finally:
            self._offline_wait = None

    def _send_connection_request(self):
        body = bytearray([ID_CONNECTION_REQUEST])
        body += struct.pack('>Q', self.guid)
        body += struct.pack('>Q', int(time.time() * 1000))
        body.append(0)  # no security
        self._queue_encapsulated(bytes(body))

    # datagram receive
    def _on_datagram(self, data):
        if not data:
            return
        pkt_id = data[0]
        if pkt_id in (0x1C, ID_OPEN_CONNECTION_REPLY_1, ID_OPEN_CONNECTION_REPLY_2,
                      ID_INCOMPATIBLE_PROTOCOL_VERSION):
            self._on_offline_packet(pkt_id, data)
            return
        if data[0] & _DATAGRAM_FLAG_VALID:
            if data[0] & _DATAGRAM_FLAG_ACK:
                self._handle_ack(data)
            elif data[0] & _DATAGRAM_FLAG_NAK:
                self._handle_nak(data)
            else:
                self._handle_datagram(data)

    def _on_offline_packet(self, pkt_id, data):
        if pkt_id == ID_UNCONNECTED_PONG:
            waiters, self._pong_waiters = self._pong_waiters, []
            # payload: id(1) + 8 time + 8 guid + 16 magic + u16 strlen + str
            strlen_off = 1 + 8 + 8 + 16
            strlen = struct.unpack_from('>H', data, strlen_off)[0]
            advert = data[strlen_off + 2:strlen_off + 2 + strlen].decode('utf-8', 'replace')
            for fut in waiters:
                if not fut.done():
                    fut.set_result(advert)
            return
        wait = getattr(self, '_offline_wait', None)
        if wait and wait[0] == pkt_id and not wait[1].done():
            wait[1].set_result(data)
        elif pkt_id == ID_INCOMPATIBLE_PROTOCOL_VERSION:
            wait = getattr(self, '_offline_wait', None)
            if wait and not wait[1].done():
                wait[1].set_exception(Exception('Incompatible RakNet protocol version'))

    def _handle_ack(self, data):
        seqs, _ = _decode_ack_ranges(data, 1)
        for s in seqs:
            self._unacked.pop(s, None)

    def _handle_nak(self, data):
        seqs, _ = _decode_ack_ranges(data, 1)
        now = time.monotonic()
        for s in seqs:
            entry = self._unacked.get(s)
            if entry:
                self._unacked[s] = (now, entry[1])
                self._resend(s, entry[1])

    def _handle_datagram(self, data):
        seq = data[1] | (data[2] << 8) | (data[3] << 16)
        self._pending_acks.add(seq)
        self._pending_naks.discard(seq)
        if seq > self._highest_seq_seen:
            for missing in range(self._highest_seq_seen + 1, seq):
                self._pending_naks.add(missing)
            self._highest_seq_seen = seq
        offset = 4
        while offset < len(data):
            pkt, offset = _EncapsulatedPacket.decode(data, offset)
            self._handle_encapsulated(pkt)

    def _handle_encapsulated(self, pkt):
        if pkt.split_id is not None:
            parts = self._split_parts.setdefault(pkt.split_id, {})
            parts[pkt.split_index] = pkt.payload
            if len(parts) < pkt.split_count:
                return
            payload = b''.join(parts[i] for i in range(pkt.split_count))
            del self._split_parts[pkt.split_id]
        else:
            payload = pkt.payload

        if pkt.reliability == RELIABLE_ORDERED:
            self._deliver_ordered(pkt.order_index, payload)
        else:
            self._deliver(payload)

    def _deliver_ordered(self, order_index, payload):
        if order_index == self._received_order_index:
            self._deliver(payload)
            self._received_order_index += 1
            while self._received_order_index in self._out_of_order:
                self._deliver(self._out_of_order.pop(self._received_order_index))
                self._received_order_index += 1
        elif order_index > self._received_order_index:
            self._out_of_order[order_index] = payload
        # else: duplicate/stale, drop

    def _deliver(self, payload):
        if not payload:
            return
        pkt_id = payload[0]
        if pkt_id == ID_CONNECTION_REQUEST_ACCEPTED:
            self._on_connection_request_accepted()
            return
        if pkt_id == ID_CONNECTED_PING:
            self._send_connected_pong(payload)
            return
        if pkt_id == ID_CONNECTED_PONG:
            return
        if pkt_id == ID_DISCONNECTION_NOTIFICATION:
            self.close('Server disconnected')
            return
        self.onEncapsulated(payload, self._addr)

    def _on_connection_request_accepted(self):
        body = bytearray([ID_NEW_INCOMING_CONNECTION])
        _write_addr(body, self.host if _looks_like_ipv4(self.host) else '0.0.0.0', self.port)
        for _ in range(20):
            _write_addr(body)
        body += struct.pack('>Q', int(time.time() * 1000))
        body += struct.pack('>Q', int(time.time() * 1000))
        self._queue_encapsulated(bytes(body))
        if self._connect_fut is not None and not self._connect_fut.done():
            self._connect_fut.set_result(True)
        self.onConnected()

    def _send_connected_pong(self, ping_payload):
        send_time = struct.unpack_from('>Q', ping_payload, 1)[0]
        body = bytearray([ID_CONNECTED_PONG])
        body += struct.pack('>Q', send_time)
        body += struct.pack('>Q', int(time.time() * 1000))
        self._queue_encapsulated(bytes(body))

    # send side
    def send_reliable(self, buffer, immediate=False):
        if not self.connected:
            return
        self._queue_encapsulated(bytes(buffer))
        if immediate:
            self._flush()

    def _queue_encapsulated(self, payload):
        order_index = self._next_order_index
        self._next_order_index += 1
        chunk_room = max(self.mtu - _HEADER_ROOM, 128)
        if len(payload) <= chunk_room:
            pkt = _EncapsulatedPacket(payload, self._next_message_index, order_index)
            self._next_message_index += 1
            self._send_queue.append(pkt)
            return
        split_id = self._next_split_id
        self._next_split_id = (self._next_split_id + 1) & 0xFFFF
        parts = [payload[i:i + chunk_room] for i in range(0, len(payload), chunk_room)]
        for i, part in enumerate(parts):
            pkt = _EncapsulatedPacket(part, self._next_message_index, order_index,
                                       split_id, len(parts), i)
            self._next_message_index += 1
            self._send_queue.append(pkt)

    def _flush(self):
        # Limit each burst so split packets do not overflow the local UDP buffer.
        sent = 0
        while self._send_queue and sent < _MAX_DATAGRAMS_PER_TICK:
            batch = []
            size = 4
            while self._send_queue and size + len(self._send_queue[0].payload) + 16 < self.mtu:
                pkt = self._send_queue.pop(0)
                batch.append(pkt)
                size += len(pkt.encode())
            if not batch:
                pkt = self._send_queue.pop(0)
                batch = [pkt]
            self._send_datagram(batch)
            sent += 1

    def _send_datagram(self, packets):
        seq = self._next_sequence
        self._next_sequence += 1
        header = bytearray([_DATAGRAM_FLAG_VALID])
        header += _u24le(seq)
        body = header + b''.join(p.encode() for p in packets)
        self._send_raw(bytes(body))
        self._unacked[seq] = (time.monotonic(), packets)

    def _resend(self, seq, packets):
        self._send_datagram(packets)
        self._unacked.pop(seq, None)  # _send_datagram re-registers under a new sequence

    # periodic tick: flush sends, ack, resend timeouts, keepalive
    async def _tick_loop(self):
        try:
            while self.connected:
                await asyncio.sleep(0.05)
                self._flush()
                if self._pending_acks:
                    ack = bytearray([_DATAGRAM_FLAG_VALID | _DATAGRAM_FLAG_ACK])
                    ack += _encode_ack_ranges(self._pending_acks)
                    self._pending_acks.clear()
                    self._send_raw(bytes(ack))
                if self._pending_naks:
                    nak = bytearray([_DATAGRAM_FLAG_VALID | _DATAGRAM_FLAG_NAK])
                    nak += _encode_ack_ranges(self._pending_naks)
                    self._pending_naks.clear()
                    self._send_raw(bytes(nak))
                now = time.monotonic()
                for seq, (sent, packets) in list(self._unacked.items()):
                    if now - sent > _RESEND_TIMEOUT:
                        self._resend(seq, packets)
        except asyncio.CancelledError:
            pass

    def close(self, reason=None):
        if not self.connected and self._transport is None:
            return
        was_connected = self.connected
        self.connected = False
        if self._tick_task is not None:
            self._tick_task.cancel()
        if self._transport is not None:
            try:
                body = bytes([ID_DISCONNECTION_NOTIFICATION])
                self._queue_encapsulated(body)
                self._flush()
            except Exception:
                pass
            self._transport.close()
            self._transport = None
        if was_connected:
            self.onCloseConnection(reason)


def _looks_like_ipv4(host):
    parts = host.split('.')
    return len(parts) == 4 and all(p.isdigit() for p in parts)
