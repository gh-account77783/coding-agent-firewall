"""Controllable native UI transport; no approval decisions live in this helper."""

import asyncio


class Dialog:
    def __init__(self):
        self.requests = {}
        self.futures = {}

    async def __call__(self, saved):
        future = asyncio.get_running_loop().create_future()
        self.requests[saved["id"]] = saved
        self.futures[saved["id"]] = future
        return await future

    def answer(self, batch_id, approve):
        self.futures[batch_id].set_result(approve)
