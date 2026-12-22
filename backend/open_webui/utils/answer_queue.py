"""FIFO admission for a single local model served by one WebUI event loop."""

import asyncio
import os
from contextlib import contextmanager
from contextvars import ContextVar

# Only direct answer dispatches carry a key. Search planning, titles and other
# model work consume capacity but never contribute to the displayed count.
_answer_id = ContextVar('answer_id', default=None)


@contextmanager
def answering(message_id):
    token = _answer_id.set(message_id)
    try:
        yield
    finally:
        _answer_id.reset(token)


class Ticket:
    def __init__(self, queue, key, exclusive=False):
        self.queue = queue
        self.key = key
        self.exclusive = exclusive
        self.ready = asyncio.Event()

    def release(self):
        self.queue.waiting.pop(self, None)
        self.queue.active.discard(self)
        if self.queue.background is self:
            self.queue.background = None
        self.queue.admit()


class AnswerQueue:
    def __init__(self, slots):
        self.slots = slots
        self.waiting = {}
        self.active = set()
        self.background = None
        self.idle = asyncio.Event()
        self.idle.set()

    def try_idle(self, interrupt):
        """Claim a single interruptible turn, never join the foreground FIFO."""
        if self.slots <= 0 or self.active or self.waiting:
            return None
        ticket = Ticket(self, None)
        ticket.interrupt = interrupt
        self.background = ticket
        self.active.add(ticket)
        self.idle.clear()
        return ticket

    def admit(self):
        # Reserve before waking the waiter. A new arrival cannot jump the line.
        while self.waiting and len(self.active) < self.slots:
            ticket = next(iter(self.waiting))
            # A renderer owns the whole GPU until its child process has exited.
            if self.active and (ticket.exclusive or any(t.exclusive for t in self.active)):
                break
            del self.waiting[ticket]
            self.active.add(ticket)
            ticket.ready.set()
        if not self.active and not self.waiting:
            self.idle.set()

    def counts(self):
        return {
            'generating': sum(ticket.key is not None for ticket in self.active),
            'waiting': sum(ticket.key is not None for ticket in self.waiting),
        }

    def ahead(self, user_id, message_id):
        count = 0
        for ticket in self.waiting:
            if ticket.key == (user_id, message_id):
                return count
            if ticket.key is not None:
                count += 1
        return None

    async def enter(self, user_id, disconnected=None, *, exclusive=False):
        self.idle.clear()
        if self.background is not None:
            self.background.interrupt()
        message_id = _answer_id.get()
        key = (user_id, message_id) if message_id else None
        ticket = Ticket(self, key, exclusive)
        self.waiting[ticket] = None
        self.admit()
        try:
            if disconnected is None:
                # Saved chat tasks are cancelled through the existing stop API.
                await ticket.ready.wait()
            elif not ticket.ready.is_set():
                # Vault requests stay attached to the HTTP connection. While
                # awaiting headers there is no StreamingResponse listener yet.
                while not ticket.ready.is_set():
                    try:
                        await asyncio.wait_for(ticket.ready.wait(), timeout=0.5)
                    except TimeoutError:
                        pass
                    if await disconnected():
                        raise ConnectionAbortedError('Client disconnected while waiting')
            return ticket
        except BaseException:
            ticket.release()
            raise


# Disabled outside the explicitly configured single-model LAN service.
answers = AnswerQueue(int(os.environ.get('LAN_CHAT_QUEUE_SLOTS', '0')))
