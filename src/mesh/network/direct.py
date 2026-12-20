"""Optional ICE path. Signalling travels inside verified inbox messages."""

import asyncio
import json
import time
from contextlib import suppress
from uuid import uuid4

from aiortc import (
    RTCConfiguration,
    RTCDataChannel,
    RTCIceServer,
    RTCPeerConnection,
    RTCSessionDescription,
)
from aiortc.exceptions import InvalidStateError

from mesh.messaging.inbox import Inbox


class Direct:
    def __init__(self, inbox: Inbox, stun=""):
        self.inbox = inbox
        self.config = RTCConfiguration(
            iceServers=[RTCIceServer(stun)] if stun.startswith("stun:") else []
        )
        self.pcs: dict[str, RTCPeerConnection] = {}
        self.channels: dict[str, RTCDataChannel] = {}
        self.sessions: dict[str, str] = {}
        self.started: dict[str, float] = {}
        self.events: asyncio.Queue[tuple[str, str]] = asyncio.Queue(128)

    def bind(self, peer, channel: RTCDataChannel):
        if channel.label != "mesh-v1":
            channel.close()
            return
        self.channels[peer] = channel

        @channel.on("message")
        def receive(data):
            if isinstance(data, str) and len(data) < 8192 and not self.events.full():
                self.events.put_nowait((peer, data))

    async def drop(self, peer):
        self.channels.pop(peer, None)
        self.sessions.pop(peer, None)
        if pc := self.pcs.pop(peer, None):
            await pc.close()

    async def close(self):
        for peer in list(self.pcs):
            await self.drop(peer)

    def ready(self, peer):
        return peer in self.channels and self.channels[peer].readyState == "open"

    def send(self, item):
        peer = item["recipient"]
        if self.ready(peer) and self.channels[peer].bufferedAmount < 65536:
            # A close during send leaves the durable relay copy queued.
            with suppress(InvalidStateError):
                self.channels[peer].send(json.dumps([item["mid"], item["body"]]))

    async def negotiate(self, peer, signal=""):
        caller = self.inbox.name < peer
        if signal:
            stamp, sid, sdp = json.loads(signal)
            if (
                not isinstance(stamp, int)
                or abs(time.time() - stamp) > 60
                or not isinstance(sid, str)
                or not isinstance(sdp, str)
            ):
                return
            if caller:
                if (
                    self.sessions.get(peer) == sid
                    and self.pcs[peer].signalingState == "have-local-offer"
                ):
                    await self.pcs[peer].setRemoteDescription(
                        RTCSessionDescription(sdp, "answer")
                    )
                return
        elif (
            not caller
            or self.ready(peer)
            or time.monotonic() - self.started.get(peer, -100) < 45
        ):
            return
        else:
            sid = uuid4().hex
            sdp = ""
        await self.drop(peer)
        self.started[peer] = time.monotonic()
        self.sessions[peer] = sid
        pc = self.pcs[peer] = RTCPeerConnection(self.config)
        if caller:
            self.bind(peer, pc.createDataChannel("mesh-v1"))
            description = await pc.createOffer()
        else:
            pc.on("datachannel", lambda channel: self.bind(peer, channel))
            await pc.setRemoteDescription(RTCSessionDescription(sdp, "offer"))
            description = await pc.createAnswer()
        await pc.setLocalDescription(description)
        self.inbox.queue(
            peer, json.dumps([int(time.time()), sid, pc.localDescription.sdp]), "ice"
        )
