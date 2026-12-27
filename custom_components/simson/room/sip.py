"""A small SIP phone over TLS: one registered line that places and answers calls."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
import hashlib
import logging
import re
import secrets
import ssl
import time

_LOGGER = logging.getLogger(__name__)

AGENT = "Simson Home Assistant"
REGISTER_EVERY = 45  # also proves that the connection still works
REGISTER_FOR = 120
REPLY_TIMEOUT = 8
RETRY_DELAYS = (0.5, 1, 2, 4, 8, 15, 30)
_COMPACT = {"f": "from", "t": "to", "i": "call-id", "m": "contact", "l": "content-length", "c": "content-type", "v": "via", "k": "supported"}
_NUMBER = re.compile(r"\+?[0-9*#]{1,32}")

REASONS = {
    403: "This line is not allowed to call that number.",
    404: "That number is not available.",
    408: "Nobody answered.",
    480: "That phone is not connected right now.",
    486: "That phone is busy.",
    487: "The call was cancelled.",
    488: "The devices could not agree on audio and video.",
    500: "The voice service could not connect the call.",
    503: "The line is not available right now.",
    600: "That phone is busy.",
    603: "The call was declined.",
}


class SipError(Exception):
    """A request failed. status is the SIP status, or 0 when no reply arrived."""

    def __init__(self, status: int = 0) -> None:
        super().__init__(REASONS.get(status, "The call could not connect."))
        self.status = status


class LoginRejected(SipError):
    """The server refused the line's password."""


@dataclass
class Message:
    first: str
    headers: list[tuple[str, str]] = field(default_factory=list)
    body: bytes = b""

    def get(self, name: str, fallback: str = "") -> str:
        return next((value for key, value in self.headers if key == name), fallback)

    def all(self, name: str) -> list[str]:
        return [value for key, value in self.headers if key == name]

    @property
    def status(self) -> int:
        return int(self.first.split(" ", 2)[1]) if self.first.startswith("SIP/2.0 ") else 0

    @property
    def method(self) -> str:
        return "" if self.status else self.first.split(" ", 1)[0]

    @property
    def branch(self) -> str:
        return parameter(self.get("via"), "branch")


def parameter(value: str, name: str) -> str:
    match = re.search(rf";\s*{name}=([^;,\s>]+)", value, re.IGNORECASE)
    return match[1] if match else ""


def address_uri(value: str) -> str:
    match = re.search(r"<([^>]+)>", value)
    return match[1] if match else value.split(";", 1)[0].strip()


def identity(value: str) -> tuple[str, str]:
    """(number, display name) of a From or To header."""
    user = re.search(r"sips?:([^@;>]+)@", value)
    name = re.match(r'\s*"((?:[^"\\]|\\.)*)"', value) or re.match(r"\s*([^<\"]+?)\s*<", value)
    label = re.sub(r"\\(.)", r"\1", name[1]) if name else ""
    return (user[1] if user else ""), "".join(char for char in label if char.isprintable())[:80]


def parse_head(data: bytes) -> Message:
    lines = data.decode("utf-8", "replace").split("\r\n")
    headers: list[tuple[str, str]] = []
    for line in lines[1:]:
        if line[:1] in (" ", "\t") and headers:
            headers[-1] = (headers[-1][0], headers[-1][1] + " " + line.strip())
            continue
        name, separator, value = line.partition(":")
        if separator:
            key = name.strip().lower()
            headers.append((_COMPACT.get(key, key), value.strip()))
    return Message(lines[0], headers)


def digest(challenge: str, method: str, uri: str, user: str, password: str, *, nonce_count: int = 1, client_nonce: str | None = None) -> str:
    """Answer an MD5 digest challenge (RFC 2617), the only kind the voice server uses."""
    if not re.match(r"\s*Digest\s", challenge, re.IGNORECASE):
        raise SipError(401)
    fields = {key.lower(): quoted if quoted is not None else plain
              for key, quoted, plain in ((m[1], m[2], m[3]) for m in re.finditer(r'(\w+)=(?:"([^"]*)"|([^,\s]+))', challenge))}
    if fields.get("algorithm", "MD5").upper() != "MD5" or "nonce" not in fields or "realm" not in fields:
        raise SipError(401)

    def md5(text: str) -> str:
        return hashlib.md5(text.encode(), usedforsecurity=False).hexdigest()

    secret, request = md5(f"{user}:{fields['realm']}:{password}"), md5(f"{method}:{uri}")
    parts = [f'username="{user}"', f'realm="{fields["realm"]}"', f'nonce="{fields["nonce"]}"', f'uri="{uri}"', "algorithm=MD5"]
    if "auth" in [item.strip() for item in fields.get("qop", "").split(",")]:
        client = client_nonce or secrets.token_hex(8)
        count = f"{nonce_count:08x}"
        parts += [f'response="{md5(":".join((secret, fields["nonce"], count, client, "auth", request)))}"', "qop=auth", f"nc={count}", f'cnonce="{client}"']
    else:
        parts.append(f'response="{md5(f"{secret}:{fields['nonce']}:{request}")}"')
    if "opaque" in fields:
        parts.append(f'opaque="{fields["opaque"]}"')
    return "Digest " + ", ".join(parts)


class Call:
    """One dialog, in either direction."""

    def __init__(self, phone: "SipPhone", call_id: str, *, outgoing: bool, peer: str, name: str = "") -> None:
        self.phone = phone
        self.call_id = call_id
        self.outgoing = outgoing
        self.peer = peer
        self.name = name
        self.remote_sdp = b""
        self.local_sdp = b""
        self.reason = ""
        self.ringing = asyncio.Event()
        self.ended: asyncio.Future[None] = asyncio.get_running_loop().create_future()
        self.established = False
        # Called when the other side changes its media during a call. Returns the new local description.
        self.on_offer: Callable[[bytes], Awaitable[bytes]] | None = None
        self._local = self._remote = self._target = ""
        self._routes: list[str] = []
        self._sequence = secrets.randbelow(10_000) + 1
        self._invite: Message | None = None
        self._branch = ""
        self._cancelled = False

    # ---- outgoing ---------------------------------------------------------

    async def invite(self, offer: bytes, timeout: float) -> bytes:
        """Ring the other side. Returns its session description, or raises SipError."""
        phone = self.phone
        uri = f"sip:{self.peer}@{phone.realm}"
        self.local_sdp = offer
        self._local = f"<sip:{phone.extension}@{phone.realm}>;tag={secrets.token_hex(6)}"
        self._remote = f"<{uri}>"
        self._target = uri
        authorization: tuple[str, str] | None = None
        deadline = time.monotonic() + timeout
        for _ in range(3):
            self._sequence += 1
            self._branch = "z9hG4bK" + secrets.token_hex(10)
            headers = [("From", self._local), ("To", self._remote), ("Call-ID", self.call_id), ("CSeq", f"{self._sequence} INVITE"),
                       ("Contact", phone.contact), ("Allow", "INVITE, ACK, BYE, CANCEL, OPTIONS, INFO"), ("Content-Type", "application/sdp")]
            if authorization:
                headers.append(authorization)
            replies = phone.begin(self._branch)
            try:
                phone.send(f"INVITE {uri} SIP/2.0", self._branch, headers, offer)
                reply = await self._final(replies, deadline)
            finally:
                phone.finish(self._branch)
            if 200 <= reply.status < 300:
                self.accepted(reply)
                if self._cancelled:  # It was answered while we were cancelling.
                    await self.hangup()
                    raise SipError(487)
                return reply.body
            phone.send(f"ACK {uri} SIP/2.0", self._branch, [("From", self._local), ("To", reply.get("to")), ("Call-ID", self.call_id), ("CSeq", f"{self._sequence} ACK")])
            if reply.status not in (401, 407) or authorization or self._cancelled:
                raise SipError(487 if self._cancelled else reply.status)
            authorization = phone.authorize(reply, "INVITE", uri)
        raise SipError(401)

    def accepted(self, reply: Message) -> None:
        self._remote = reply.get("to")
        self._target = address_uri(reply.get("contact")) or self._target
        self._routes = [route.strip() for value in reversed(reply.all("record-route")) for route in reversed(value.split(","))]
        self.remote_sdp = reply.body
        self.established = True
        self.phone.calls[self.call_id] = self
        self._acknowledge()

    async def _final(self, replies: asyncio.Queue[Message | None], deadline: float) -> Message:
        while True:
            try:
                async with asyncio.timeout(max(0.1, deadline - time.monotonic())):
                    reply = await replies.get()
            except TimeoutError:
                if self._cancelled:
                    raise SipError(487) from None
                self.cancel()
                self._cancelled = False
                raise SipError(408) from None
            if reply is None:
                raise SipError(0)
            if reply.status >= 200:
                return reply
            if reply.status in (180, 183):
                self.ringing.set()

    def cancel(self) -> None:
        """Stop an outgoing call that nobody answered yet."""
        if self.established or self._cancelled or not self._branch:
            return
        self._cancelled = True
        self.phone.send(f"CANCEL sip:{self.peer}@{self.phone.realm} SIP/2.0", self._branch, [
            ("From", self._local), ("To", self._remote), ("Call-ID", self.call_id), ("CSeq", f"{self._sequence} CANCEL")])

    def _acknowledge(self) -> None:
        headers = [("From", self._local), ("To", self._remote), ("Call-ID", self.call_id), ("CSeq", f"{self._sequence} ACK")]
        headers += [("Route", route) for route in self._routes]
        self.phone.send(f"ACK {self._target} SIP/2.0", "z9hG4bK" + secrets.token_hex(10), headers)

    # ---- incoming ---------------------------------------------------------

    def offered(self, invite: Message) -> None:
        self._invite = invite
        self._local = invite.get("to") + (f";tag={secrets.token_hex(6)}" if not parameter(invite.get("to"), "tag") else "")
        self._remote = invite.get("from")
        self._target = address_uri(invite.get("contact"))
        self._routes = [route.strip() for value in invite.all("record-route") for route in value.split(",")]
        self.remote_sdp = invite.body

    def answer(self, description: bytes) -> None:
        if self._invite is None or self.ended.done():
            raise SipError(487)
        self.local_sdp = description
        self.established = True
        self.phone.reply(self._invite, 200, "OK", to=self._local, body=description)

    def reject(self, status: int = 603, text: str = "Decline") -> None:
        if self._invite is not None and not self.established and not self.ended.done():
            self.phone.reply(self._invite, status, text, to=self._local)
        self.finish("")

    # ---- both -------------------------------------------------------------

    async def request(self, method: str, content_type: str = "", body: bytes = b"") -> int:
        """Send a request inside the call and return the reply status."""
        authorization: tuple[str, str] | None = None
        for _ in range(2):
            self._sequence += 1
            branch = "z9hG4bK" + secrets.token_hex(10)
            headers = [("From", self._local), ("To", self._remote), ("Call-ID", self.call_id), ("CSeq", f"{self._sequence} {method}"), ("Contact", self.phone.contact)]
            headers += [("Route", route) for route in self._routes]
            if content_type:
                headers.append(("Content-Type", content_type))
            if authorization:
                headers.append(authorization)
            replies = self.phone.begin(branch)
            try:
                self.phone.send(f"{method} {self._target} SIP/2.0", branch, headers, body)
                async with asyncio.timeout(REPLY_TIMEOUT):
                    while (reply := await replies.get()) is not None and reply.status < 200:
                        pass
            except TimeoutError:
                return 408
            finally:
                self.phone.finish(branch)
            if reply is None:
                return 0
            if reply.status not in (401, 407) or authorization:
                return reply.status
            authorization = self.phone.authorize(reply, method, self._target)
        return 401

    async def hangup(self) -> None:
        if self.ended.done():
            return
        if self.established:
            self.finish("")
            await self.request("BYE")
        elif self.outgoing:
            self.cancel()
        else:
            self.reject()

    def finish(self, reason: str) -> None:
        self.reason = self.reason or reason
        self.phone.calls.pop(self.call_id, None)
        if not self.ended.done():
            self.ended.set_result(None)

    async def handle(self, message: Message) -> None:
        """A request from the server that belongs to this call."""
        phone, method = self.phone, message.method
        if method == "BYE":
            phone.reply(message, 200, "OK")
            self.finish("")
        elif method == "CANCEL":
            phone.reply(message, 200, "OK")
            if self._invite is not None and not self.established:
                phone.reply(self._invite, 487, "Request Terminated", to=self._local)
                self.finish("missed")
        elif method in ("INVITE", "UPDATE"):
            if not self.established:
                if method == "INVITE" and self._invite and message.get("cseq") == self._invite.get("cseq"):
                    return  # A repeat of the invitation that is still ringing.
                phone.reply(message, 491, "Request Pending")
                return
            description = b""
            if message.body and self.on_offer:
                try:
                    description = await self.on_offer(message.body)
                except ValueError:
                    phone.reply(message, 488, "Not Acceptable Here")
                    return
                self.local_sdp, self.remote_sdp = description, message.body
            elif method == "INVITE":
                description = self.local_sdp
            phone.reply(message, 200, "OK", body=description)
        elif method != "ACK":
            phone.reply(message, 200, "OK")


class SipPhone:
    """Keeps one line registered and hands its calls to the owner."""

    def __init__(
        self, host: str, port: int, realm: str, extension: str, password: str, *, tls: ssl.SSLContext | None,
        server_name: str | None = None, on_state: Callable[[str], None], on_call: Callable[[Call], None],
    ) -> None:
        self.host, self.port, self.realm, self.extension = host, port, realm, extension
        self._password, self._tls, self._server_name = password, tls, server_name or host
        self._on_state, self._on_call = on_state, on_call
        self.calls: dict[str, Call] = {}
        self.state = "connecting"
        self.local_address = "127.0.0.1"
        self.server_address = ""
        self.contact = ""
        self._writer: asyncio.StreamWriter | None = None
        self._replies: dict[str, asyncio.Queue[Message | None]] = {}
        self._tasks: set[asyncio.Task[None]] = set()
        self._register_id = secrets.token_hex(12)
        self._register_sequence = 0
        self._wake = asyncio.Event()

    # ---- connection ---------------------------------------------------------

    def _set(self, state: str) -> None:
        if self.state != state:
            self.state = state
            self._on_state(state)

    async def run(self) -> None:
        """Stay registered until cancelled. Raises LoginRejected when the password no longer works."""
        attempt = 0
        try:
            while True:
                started = time.monotonic()
                try:
                    await self._session()
                except LoginRejected:
                    self._set("login_rejected")
                    raise
                except (OSError, SipError, asyncio.IncompleteReadError, TimeoutError, ValueError) as error:
                    _LOGGER.debug("Room line %s lost its connection: %s", self.extension, type(error).__name__)
                self._set("reconnecting")
                attempt = 0 if time.monotonic() - started > 60 else attempt + 1
                self._wake.clear()
                try:
                    async with asyncio.timeout(RETRY_DELAYS[min(attempt, len(RETRY_DELAYS) - 1)]):
                        await self._wake.wait()
                except TimeoutError:
                    pass
        finally:
            for task in tuple(self._tasks):
                task.cancel()

    def retry_now(self) -> None:
        self._wake.set()

    async def _session(self) -> None:
        async with asyncio.timeout(REPLY_TIMEOUT):
            reader, writer = await asyncio.open_connection(self.host, self.port, ssl=self._tls, server_hostname=self._server_name if self._tls else None)
        self._writer = writer
        self.local_address, port = writer.get_extra_info("sockname")[:2]
        self.server_address = writer.get_extra_info("peername")[0]
        self.contact = f"<sip:{self.extension}@{self.local_address}:{port};transport={'tls' if self._tls else 'tcp'}>"
        receive = asyncio.create_task(self._receive(reader))
        renew = asyncio.create_task(self._renew())
        try:
            done, _ = await asyncio.wait((receive, renew), return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                task.result()
        finally:
            receive.cancel()
            renew.cancel()
            await asyncio.gather(receive, renew, return_exceptions=True)
            self._writer = None
            for replies in self._replies.values():
                replies.put_nowait(None)
            for call in tuple(self.calls.values()):
                if not call.established:
                    call.finish("The voice connection was interrupted.")
            writer.close()

    async def _renew(self) -> None:
        while True:
            await self._register(REGISTER_FOR)
            self._set("ready")
            await asyncio.sleep(REGISTER_EVERY)

    async def _register(self, expires: int) -> None:
        uri = f"sip:{self.realm}"
        address = f"<sip:{self.extension}@{self.realm}>"
        tag = secrets.token_hex(6)
        authorization: tuple[str, str] | None = None
        for _ in range(3):
            self._register_sequence += 1
            branch = "z9hG4bK" + secrets.token_hex(10)
            headers = [("From", f"{address};tag={tag}"), ("To", address), ("Call-ID", self._register_id), ("CSeq", f"{self._register_sequence} REGISTER"),
                       ("Contact", f"{self.contact};expires={expires}"), ("Expires", str(expires))]
            if authorization:
                headers.append(authorization)
            replies = self.begin(branch)
            try:
                self.send(f"REGISTER {uri} SIP/2.0", branch, headers)
                async with asyncio.timeout(REPLY_TIMEOUT):
                    while (reply := await replies.get()) is not None and reply.status < 200:
                        pass
            finally:
                self.finish(branch)
            if reply is None:
                raise SipError(0)
            if 200 <= reply.status < 300:
                return
            if reply.status in (401, 407):
                challenge = reply.get("www-authenticate") or reply.get("proxy-authenticate")
                if authorization and not re.search(r"stale=\"?true", challenge, re.IGNORECASE):
                    raise LoginRejected(403)
                authorization = self.authorize(reply, "REGISTER", uri)
                continue
            if reply.status == 403:
                raise LoginRejected(403)
            raise SipError(reply.status)
        raise LoginRejected(403)

    async def _receive(self, reader: asyncio.StreamReader) -> None:
        while True:
            head = await reader.readuntil(b"\r\n\r\n")
            head = head.lstrip(b"\r\n")
            if not head:
                continue
            message = parse_head(head[:-4])
            size = int(message.get("content-length", "0") or 0)
            if not 0 <= size <= 65536:
                raise ValueError("SIP message too large")
            if size:
                message.body = await reader.readexactly(size)
            if message.status:
                self._answered(message)
            else:
                self._requested(message)

    def _answered(self, message: Message) -> None:
        replies = self._replies.get(message.branch)
        if replies is not None and not message.get("cseq").endswith("CANCEL"):
            replies.put_nowait(message)
            return
        if message.status < 200 or not message.get("cseq").endswith("INVITE"):
            return
        call = self.calls.get(message.get("call-id"))
        if message.status >= 300:
            self.send(f"ACK {address_uri(message.get('to'))} SIP/2.0", message.branch, [
                ("From", message.get("from")), ("To", message.get("to")), ("Call-ID", message.get("call-id")),
                ("CSeq", message.get("cseq").split(" ")[0] + " ACK")])
        elif call and call.outgoing and call.established:
            call._acknowledge()  # The server did not see our ACK.
        elif call and call.outgoing:
            call.accepted(message)  # Answered just after we gave up.
            self._spawn(call.hangup())

    def _requested(self, message: Message) -> None:
        call = self.calls.get(message.get("call-id"))
        if call is not None:
            self._spawn(call.handle(message))
        elif message.method == "INVITE":
            number, name = identity(message.get("from"))
            self.reply(message, 100, "Trying")
            call = Call(self, message.get("call-id"), outgoing=False, peer=number, name=name)
            call.offered(message)
            self.calls[call.call_id] = call
            self.reply(message, 180, "Ringing", to=call._local)
            self._on_call(call)
        elif message.method in ("BYE", "CANCEL"):
            self.reply(message, 481, "Call Does Not Exist")
        elif message.method != "ACK":
            self.reply(message, 200, "OK")

    def _spawn(self, work: Awaitable[None]) -> None:
        async def guarded() -> None:
            try:
                await work
            except (SipError, OSError, ValueError) as error:
                _LOGGER.debug("Room line %s could not handle a request: %s", self.extension, type(error).__name__)

        task = asyncio.create_task(guarded())
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    # ---- messages -----------------------------------------------------------

    def begin(self, branch: str) -> asyncio.Queue[Message | None]:
        replies: asyncio.Queue[Message | None] = asyncio.Queue()
        self._replies[branch] = replies
        return replies

    def finish(self, branch: str) -> None:
        self._replies.pop(branch, None)

    def authorize(self, reply: Message, method: str, uri: str) -> tuple[str, str]:
        proxy = reply.status == 407
        challenge = reply.get("proxy-authenticate" if proxy else "www-authenticate")
        return ("Proxy-Authorization" if proxy else "Authorization", digest(challenge, method, uri, self.extension, self._password))

    def _write(self, first: str, headers: list[tuple[str, str]], body: bytes) -> None:
        if self._writer is None or self._writer.is_closing():
            raise SipError(0)
        if any("\r" in value or "\n" in value for _, value in headers) or "\r" in first or "\n" in first:
            raise ValueError("Line break in a SIP header")
        rows = [first, *(f"{name}: {value}" for name, value in headers), f"Content-Length: {len(body)}", "", ""]
        self._writer.write("\r\n".join(rows).encode() + body)

    def send(self, first: str, branch: str, headers: list[tuple[str, str]], body: bytes = b"") -> None:
        transport = "TLS" if self._tls else "TCP"
        via = f"SIP/2.0/{transport} {self.local_address};branch={branch};rport"
        self._write(first, [("Via", via), ("Max-Forwards", "70"), ("User-Agent", AGENT), *headers], body)

    def reply(self, request: Message, status: int, text: str, *, to: str | None = None, body: bytes = b"") -> None:
        headers = [("Via", via) for via in request.all("via")]
        headers += [("Record-Route", route) for route in request.all("record-route")]
        headers += [("From", request.get("from")), ("To", to or request.get("to")), ("Call-ID", request.get("call-id")), ("CSeq", request.get("cseq")),
                    ("Contact", self.contact), ("User-Agent", AGENT)]
        if body:
            headers.append(("Content-Type", "application/sdp"))
        try:
            self._write(f"SIP/2.0 {status} {text}", headers, body)
        except SipError:
            pass  # The connection closed. The call ends with it.

    def dial(self, number: str) -> Call:
        if not _NUMBER.fullmatch(number):
            raise SipError(404)
        call = Call(self, f"{secrets.token_hex(12)}@{self.realm}", outgoing=True, peer=number)
        self.calls[call.call_id] = call
        return call
