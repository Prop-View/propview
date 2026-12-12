#!/usr/bin/env python3
"""Generate the marketing landing page's architectural imagery.

Same pipeline as the SWARA project's scripts/generate-images.py: the public
Hugging Face Space `mcp-tools/FLUX.1-Krea-dev` (tool FLUX_1_Krea_dev_infer)
over its Gradio MCP endpoint, with `mcp-tools/Qwen-Image` as a fallback.
No key is required; set HF_TOKEN for a larger ZeroGPU quota. Never hardcode it.

  python3 landing-page/scripts/generate-landing-images.py [--only hero,cta] [--force] [--workers 2]
  PROVIDER=aicreate python3 landing-page/scripts/generate-landing-images.py   # free FLUX via AICreate when the ZeroGPU quota is spent

Each image is written to landing-page/public/landing/<id>.webp plus <id>-md.webp (1024w)
and <id>-sm.webp (640w) for srcset. Existing files are skipped unless --force.
"""
import io
import json
import os
import re
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed

from PIL import Image

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "public", "landing")
TOKEN = os.environ.get("HF_TOKEN", "")
EP = {
    "flux": ("https://mcp-tools-flux-1-krea-dev.hf.space/gradio_api/mcp/", "FLUX_1_Krea_dev_infer"),
    "qwen": ("https://mcp-tools-qwen-image.hf.space/gradio_api/mcp/", "Qwen_Image_generate_image"),
}
NEG = "text, letters, signage, watermark, logo, blurry, distorted geometry, warped windows, people's faces"

# One shared grade keeps the collection cohesive: "Blue Hour" -- cool ink-blue
# dusk outside, warm amber lamplight inside. The brand idea is a lit window:
# someone is always home.
STYLE = (
    "editorial architectural photography at blue hour, deep ink-blue dusk sky, warm amber lamplight "
    "glowing from interiors, cinematic contrast, shot on medium format, subtle film grain, "
    "precise straight verticals, photorealistic, no text, no signage, no watermark"
)
INTERIOR = (
    "editorial interior photography in the evening, warm amber lamplight, deep blue dusk visible through "
    "the windows, rich shadows, calm, shot on medium format, subtle film grain, photorealistic, "
    "no text, no watermark"
)
WIDE, TALL = (1536, 864), (896, 1152)

# (id, size, subject, style)
JOBS = [
    ("hero", WIDE, "a long low contemporary house of pale stone and dark timber on a gentle hillside, every "
     "window glowing warm, house in the lower third, vast deep-blue evening sky above with the first star, "
     "low wide-angle view, quiet and expansive", STYLE),
    ("problem", WIDE, "an empty real estate agency office at night seen through its glass front from the street, "
     "a single desk lamp left on beside a telephone on a stone desk, dark interior, blue street light", STYLE),
    ("facade", TALL, "close detail of a contemporary apartment facade at dusk, a grid of deep stone window "
     "reveals, a few windows glowing amber and others dark, ink-blue sky, abstract geometric", STYLE),
    ("balconies", TALL, "looking up at a residential tower at blue hour with deep concrete balconies and "
     "planters, scattered windows glowing warm amber, strong perspective", STYLE),
    ("courtyard", WIDE, "a contemporary courtyard house at blue hour with a long still reflecting pool, "
     "white rendered walls, olive tree lit from below, warm light spilling from glass doors", STYLE),
    ("living", WIDE, "a contemporary living room with oak floors, a low linen sofa, travertine coffee table, "
     "a single glowing floor lamp, floor-to-ceiling windows onto a garden at dusk", INTERIOR),
    ("kitchen", WIDE, "a refined contemporary kitchen with a long honed stone island, fluted dark oak "
     "cabinetry, low pendant lights glowing over the island, dusk outside the window", INTERIOR),
    ("bedroom", TALL, "a serene contemporary bedroom with warm plaster walls, a low oak bed with rumpled "
     "oatmeal linen, a glowing bedside lamp, a tall arched window showing deep blue dusk", INTERIOR),
    ("discovery", WIDE, "a modern villa at blue hour with warm light glowing from every window, flat roof, "
     "timber and glass, reflected in still water, dark trees, cinematic", STYLE),
    ("voice", WIDE, "abstract architecture: soft ripples of warm amber lamplight and deep blue shadow across "
     "a curved plaster wall, like sound waves, minimal, sculptural", INTERIOR),
    ("plans", WIDE, "top-down view of an architect's dark oak desk at night under a single warm desk lamp, "
     "floor plans, a white architectural model house, stone samples, a pencil", INTERIOR),
    ("visit", WIDE, "a couple seen from behind walking along a stone path toward the glowing open front door "
     "of a contemporary timber house at dusk, garden planting, inviting", STYLE),
    ("call", WIDE, "a hand holding a smartphone to the ear beside a tall window overlooking a leafy "
     "residential street at dusk, face out of frame, warm lamp inside, shallow depth of field", INTERIOR),
    ("keys", WIDE, "a set of house keys on a honed travertine table beside a small glowing table lamp, "
     "evening, blue window light behind, minimal still life", INTERIOR),
    ("handover", WIDE, "a real estate agent in a dark tailored coat, seen from behind, opening the glass front "
     "door of a contemporary home at dusk, warm light pouring out, faces not visible", STYLE),
    ("splash", WIDE, "a tall arched doorway set in a pale limestone wall at blue hour, the door open and warm "
     "amber light pouring out from the hallway inside, perfectly symmetrical and centered, deep blue evening "
     "on either side, quiet and cinematic", STYLE),
    ("cta", WIDE, "a contemporary hillside home at night cantilevered over a dark landscape, interiors "
     "glowing warm amber, deep ink-blue sky with stars, large empty sky, cinematic", STYLE),
]


def ratio(w, h):
    opts = {"1:1": 1, "16:9": 16 / 9, "9:16": 9 / 16, "4:3": 4 / 3, "3:4": 3 / 4, "3:2": 1.5, "2:3": 2 / 3}
    return min(opts, key=lambda k: abs(opts[k] - w / h))


def call(model, prompt, w, h):
    url, tool = EP[model]
    if model == "flux":
        args = {"prompt": prompt, "width": w, "height": h, "randomize_seed": True,
                "guidance_scale": 4.5, "num_inference_steps": 24}
    else:
        args = {"prompt": prompt, "aspect_ratio": ratio(w, h), "negative_prompt": NEG, "num_inference_steps": 16}
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                       "params": {"name": tool, "arguments": args}}).encode()
    hdr = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
    if TOKEN:
        hdr["Authorization"] = "Bearer " + TOKEN
    raw = urllib.request.urlopen(urllib.request.Request(url, data=body, headers=hdr), timeout=600).read().decode()
    m = re.search(r"https://[^\s\"'\\)]+?\.(?:webp|png|jpe?g)", raw)
    if not m:
        raise RuntimeError(raw[:300].replace("\n", " "))
    return urllib.request.urlopen(m.group(0), timeout=120).read()


AIC = "https://aicreate.com/api/mcp"  # SWARA's default: free FLUX over MCP, no key (the service keeps prompts/outputs)


def call_aicreate(prompt, w, h):
    import base64
    sc = min(1.0, 1536 / max(w, h))
    gw, gh = int(w * sc) // 16 * 16, int(h * sc) // 16 * 16
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {
        "name": "generate_image", "arguments": {"prompt": prompt, "width": gw, "height": gh}}}).encode()
    hdr = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream",
           "User-Agent": "site-build/1.0"}
    raw = urllib.request.urlopen(urllib.request.Request(AIC, data=body, headers=hdr), timeout=120).read().decode()
    for line in raw.splitlines():
        if line.startswith("data: "):
            d = json.loads(line[6:])
            for c in d.get("result", {}).get("content", []):
                if c.get("type") == "image":
                    return base64.b64decode(c["data"])
            raise RuntimeError(line[:300])
    raise RuntimeError(raw[:300])


def save(data, name, w, h):
    im = Image.open(io.BytesIO(data)).convert("RGB")
    tr = w / h
    if abs(im.width / im.height - tr) > 0.02:
        if im.width / im.height > tr:
            nw = int(im.height * tr)
            x = (im.width - nw) // 2
            im = im.crop((x, 0, x + nw, im.height))
        else:
            nh = int(im.width / tr)
            y = (im.height - nh) // 3
            im = im.crop((0, y, im.width, y + nh))
    os.makedirs(OUT, exist_ok=True)
    im.save(os.path.join(OUT, f"{name}.webp"), "WEBP", quality=82, method=6)
    for suffix, width in (("md", 1024), ("sm", 640)):
        if im.width > width:
            im.resize((width, round(width * im.height / im.width)), Image.LANCZOS).save(
                os.path.join(OUT, f"{name}-{suffix}.webp"), "WEBP", quality=78, method=6)


def run(job):
    name, (w, h), subject, style = job
    prompt = f"{subject}. {style}"
    err = None
    if os.environ.get("PROVIDER", "flux") == "aicreate":
        for _ in range(12):  # AICreate rate-limits per network and says how long to wait
            try:
                save(call_aicreate(prompt, w, h), name, w, h)
                return f"OK   {name} (aicreate)"
            except Exception as e:  # noqa: BLE001
                err = e
                m = re.search(r"retry in ~?(\d+)s", str(e))
                time.sleep(int(m.group(1)) + 2 if m else 8)
        return f"FAIL {name}: {err}"
    order = ["flux", "qwen"]
    for attempt in range(4):
        model = order[0] if attempt < 2 else order[1]
        try:
            save(call(model, prompt, w, h), name, w, h)
            return f"OK   {name} ({model})"
        except Exception as e:  # noqa: BLE001
            err = e
            if "ZeroGPU" in str(e):
                return f"FAIL {name}: ZeroGPU quota exhausted -- set HF_TOKEN or PROVIDER=aicreate"
            time.sleep(4 + attempt * 6)
    return f"FAIL {name}: {err}"


def main():
    only = next((a.split("=", 1)[1] for a in sys.argv if a.startswith("--only=")), None)
    if "--only" in sys.argv:
        only = sys.argv[sys.argv.index("--only") + 1]
    workers = int(sys.argv[sys.argv.index("--workers") + 1]) if "--workers" in sys.argv else 2
    jobs = [j for j in JOBS if not only or j[0] in only.split(",")]
    if "--force" not in sys.argv:
        jobs = [j for j in jobs if not os.path.exists(os.path.join(OUT, f"{j[0]}.webp"))]
    print(f"{len(jobs)} images to generate", flush=True)
    with ThreadPoolExecutor(workers) as ex:
        for f in as_completed([ex.submit(run, j) for j in jobs]):
            print(f.result(), flush=True)


if __name__ == "__main__":
    main()
