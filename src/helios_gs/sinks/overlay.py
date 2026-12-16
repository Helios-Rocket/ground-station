"""Local HTTP server feeding OBS (and any browser) with live telemetry and video.

Endpoints (default ``http://127.0.0.1:8765``):

=========================  ==================================================
``/``                      Overlay page for an OBS *Browser Source*.
                           ``?video=cam1,cam2`` adds video tiles.
``/ws``                    WebSocket pushing the latest-state JSON at ``push_hz``.
``/api/state``             Same JSON, one-shot (debugging / scripts).
``/video/<name>.mjpg``     MJPEG stream of a ``video`` plugin's frames.
``/video/<name>.jpg``      Single latest frame.
=========================  ==================================================

The ground station owns the cameras (most OSes allow one opener per camera);
OBS pulls the MJPEG streams from here, so recording and streaming share one
capture.
"""

from __future__ import annotations

import asyncio
import json
import threading
import time
from typing import Any

import cv2
from aiohttp import web
from pydantic import BaseModel

from ..core.messages import Message
from ..core.plugin import Plugin, State, register_plugin
from .recorders import _json_default

OVERLAY_HTML = """<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>Helios Overlay</title>
<style>
 body{margin:0;background:transparent;font-family:system-ui,sans-serif;color:#fff}
 #panel{position:absolute;left:24px;bottom:24px;background:rgba(10,14,22,.72);
   border-radius:10px;padding:14px 18px;min-width:360px}
 h1{font-size:15px;margin:0 0 8px;letter-spacing:.08em;color:#9fd3ff}
 .row{display:flex;justify-content:space-between;gap:24px;font-size:20px;line-height:1.5}
 .k{color:#aab}.v{font-variant-numeric:tabular-nums;font-weight:600}
 #videos{display:flex;flex-wrap:wrap;gap:8px;padding:8px}
 #videos img{height:360px;border-radius:6px;background:#000}
 #age{font-size:12px;color:#889;margin-top:6px}
</style></head><body>
<div id="videos"></div>
<div id="panel"><h1>HELIOS LIVE TELEMETRY</h1><div id="rows"></div><div id="age"></div></div>
<script>
const q=new URLSearchParams(location.search);
(q.get('video')||'').split(',').filter(Boolean).forEach(n=>{
  const i=document.createElement('img');i.src='/video/'+n+'.mjpg';
  document.getElementById('videos').appendChild(i);});
const fmt=(v,d=1)=>v==null?'—':(+v).toFixed(d);
let VEH={};
const lbl=s=>{const v=VEH[s.split('.')[0]];return (v&&v!=='ground'?v.toUpperCase()+' ':'')+s;};
function render(s){
  VEH=s.vehicles||{};
  const r=[];
  for(const [src,p] of Object.entries(s.position||{})){
    if(src.endsWith('.gs'))continue;
    r.push([lbl(src)+' alt',fmt(p.alt_m,0)+' m']);
    r.push([lbl(src)+' pos',fmt(p.lat,5)+', '+fmt(p.lon,5)]);
  }
  for(const [src,t] of Object.entries(s.telemetry||{})){
    if(t.height_m!=null)r.push([lbl(src)+' height',fmt(t.height_m,0)+' m']);
    if(t.speed_mps!=null)r.push([lbl(src)+' speed',fmt(t.speed_mps,1)+' m/s']);
    if(t.state)r.push([lbl(src)+' state',t.state]);
  }
  for(const [n,t] of Object.entries(s.tracker||{}))
    r.push([lbl(n),'az '+fmt(t.az)+'°  el '+fmt(t.el)+'°  '+(t.mode||'')]);
  document.getElementById('rows').innerHTML=r.map(([k,v])=>
    `<div class="row"><span class="k">${k}</span><span class="v">${v}</span></div>`).join('');
  document.getElementById('age').textContent=new Date(s.t*1000).toLocaleTimeString();
}
function connect(){
  const ws=new WebSocket((location.protocol==='https:'?'wss://':'ws://')+location.host+'/ws');
  ws.onmessage=e=>render(JSON.parse(e.data));
  ws.onclose=()=>setTimeout(connect,1000);
}
connect();
</script></body></html>"""


class OverlayOptions(BaseModel):
    host: str = "127.0.0.1"
    port: int = 8765
    push_hz: float = 10.0
    mjpeg_fps: float = 30.0
    jpeg_quality: int = 80
    patterns: list[str] = ["telemetry.*", "position.*", "tracker.*", "autoaim.*", "stream.*"]


@register_plugin("overlay")
class OverlayServer(Plugin):
    """HTTP overlay page, live-state websocket and MJPEG video for OBS."""

    Options = OverlayOptions
    stop_order = 50

    def __init__(self, *a: Any, **kw: Any):
        super().__init__(*a, **kw)
        self.latest: dict[str, dict[str, Any]] = {}
        self._lock = threading.Lock()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._ready = threading.Event()
        self.url = f"http://{self.opts.host}:{self.opts.port}"

    # --------------------------------------------------------------- state cache
    def on_start(self) -> None:
        self.subscribe(*self.opts.patterns, handler=self._on_msgs, maxsize=20_000)

    def _on_msgs(self, msgs: list[Message]) -> None:
        with self._lock:
            for m in msgs:
                cat, _, name = m.topic.partition(".")
                self.latest.setdefault(cat, {})[name] = m.data

    def state_json(self) -> str:
        with self._lock:
            snap = {k: dict(v) for k, v in self.latest.items()}
        snap["t"] = time.time()
        app = self.ctx.app
        snap["vehicles"] = app.vehicles() if app else {}
        return json.dumps(snap, default=_json_default)

    # -------------------------------------------------------------------- server
    def run(self) -> None:
        self._loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self._loop)
        try:
            self._loop.run_until_complete(self._serve())
        except OSError as e:
            self.set_state(State.ERROR, f"cannot bind {self.url}: {e}")
            self._ready.set()
        finally:
            self._loop.close()

    async def _serve(self) -> None:
        app = web.Application()
        app.add_routes([
            web.get("/", self._index),
            web.get("/ws", self._ws),
            web.get("/api/state", self._api_state),
            web.get("/video/{name}.mjpg", self._mjpeg),
            web.get("/video/{name}.jpg", self._jpeg),
        ])
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, self.opts.host, self.opts.port)
        await site.start()
        self.set_state(State.OK, self.url)
        self.log.info("overlay at %s/", self.url)
        self._ready.set()
        try:
            while not self.stopping:
                await asyncio.sleep(0.1)
        finally:
            await runner.cleanup()

    def wait_ready(self, timeout: float = 5.0) -> bool:
        return self._ready.wait(timeout)

    async def _index(self, request: web.Request) -> web.Response:
        return web.Response(text=OVERLAY_HTML, content_type="text/html")

    async def _api_state(self, request: web.Request) -> web.Response:
        return web.Response(text=self.state_json(), content_type="application/json")

    async def _ws(self, request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse(heartbeat=10)
        await ws.prepare(request)
        self.count("ws_clients")
        period = 1.0 / self.opts.push_hz

        async def drain_incoming() -> None:
            # Reading is required so close frames from the client are answered
            # promptly (otherwise the browser waits out its close timeout).
            async for _ in ws:
                pass

        reader = asyncio.create_task(drain_incoming())
        try:
            while not ws.closed and not reader.done() and not self.stopping:
                await ws.send_str(self.state_json())
                await asyncio.sleep(period)
        except (ConnectionResetError, RuntimeError):
            pass
        finally:
            reader.cancel()
            await ws.close()
        return ws

    def _video_plugin(self, name: str) -> Any:
        app = self.ctx.app
        p = app.plugins.get(name) if app else None
        if p is None or not hasattr(p, "latest"):
            raise web.HTTPNotFound(text=f"no video source {name!r}")
        return p

    def _encode(self, frame: Any) -> bytes:
        ok, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, self.opts.jpeg_quality])
        return buf.tobytes() if ok else b""

    async def _jpeg(self, request: web.Request) -> web.Response:
        p = self._video_plugin(request.match_info["name"])
        if p.latest is None:
            raise web.HTTPServiceUnavailable(text="no frame yet")
        data = await asyncio.get_running_loop().run_in_executor(None, self._encode, p.latest)
        return web.Response(body=data, content_type="image/jpeg")

    async def _mjpeg(self, request: web.Request) -> web.StreamResponse:
        p = self._video_plugin(request.match_info["name"])
        resp = web.StreamResponse(headers={
            "Content-Type": "multipart/x-mixed-replace; boundary=frame",
            "Cache-Control": "no-cache"})
        await resp.prepare(request)
        loop = asyncio.get_running_loop()
        period = 1.0 / self.opts.mjpeg_fps
        last_t = 0.0
        try:
            while not self.stopping:
                frame, t = p.latest, p.latest_t
                if frame is None or t == last_t:
                    await asyncio.sleep(period / 2)
                    continue
                last_t = t
                # JPEG encoding releases the GIL; do it off the event loop.
                jpg = await loop.run_in_executor(None, self._encode, frame)
                await resp.write(b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: "
                                 + str(len(jpg)).encode() + b"\r\n\r\n" + jpg + b"\r\n")
                self.count("mjpeg_frames")
                await asyncio.sleep(period)
        except (ConnectionResetError, RuntimeError):
            pass
        return resp
