```
   ███████╗██████╗ ██╗   ██╗      ██████╗ ███████╗ ██████╗ ██╗███╗   ██╗████████╗
   ██╔════╝██╔══██╗╚██╗ ██╔╝     ██╔════╝ ██╔════╝██╔═══██╗██║████╗  ██║╚══██╔══╝
   ███████╗██████╔╝ ╚████╔╝█████╗██║  ███╗█████╗  ██║   ██║██║██╔██╗ ██║   ██║
   ╚════██║██╔═══╝   ╚██╔╝ ╚════╝██║   ██║██╔══╝  ██║   ██║██║██║╚██╗██║   ██║
   ███████║██║        ██║        ╚██████╔╝███████╗╚██████╔╝██║██║ ╚████║   ██║
   ╚══════╝╚═╝        ╚═╝         ╚═════╝ ╚══════╝ ╚═════╝ ╚═╝╚═╝  ╚═══╝   ╚═╝
                     L O C A T I O N   I N T E L L I G E N C E
```

**Developed by SPYDIRBYTE**

![Python](https://img.shields.io/badge/python-3.9%2B-0b101c?style=flat-square&labelColor=050810)
![Flask](https://img.shields.io/badge/flask-3.0-0b101c?style=flat-square&labelColor=050810)
![License](https://img.shields.io/badge/license-MIT-00e5ff?style=flat-square&labelColor=050810)

Drop in a photo. Pull whatever EXIF it's hiding. Click a shadow to pin
down a latitude band. Let a vision model call out signage, architecture,
vegetation — anything that narrows the map. Every clue lands in one
place, on one interactive map, and you make the final call.

---

### What this actually does — and what it doesn't pretend to do

No tool anywhere — published, private, whatever — points at a random
photo and hands you an exact address. Not this one either. Even Stanford's
PIGEON, genuinely the best geolocation model out there, nails country and
region consistently and city-level when you're lucky. That's the real
ceiling right now, and anything selling you more than that is selling you
hype.

What actually works, and works well: the same methodology Bellingcat and
real GeoOSINT analysts run by hand, just a lot faster. Extract the clues,
lay them out, let a human do the synthesis. This tool never states a
final location on its own — it hands you evidence and gets out of the way.

### What's in the box

| Module | What it does | Notes |
|---|---|---|
| **Interactive map** | EXIF's exact point in teal. Sun-calc's candidate latitude as an amber band across every longitude. Your own working-theory pins in orange — click the map, drop a note | Leaflet, dark tiles |
| **EXIF/GPS pull** | Camera info, timestamp, GPS coordinates if they're in there | Local parsing, nothing leaves your machine for this one |
| **Vision clue extraction** | Send the photo to Claude or GPT-4o (your own key), get back architecture, signage, vegetation, road conventions. Faces stay out of it, always. For OpenAI specifically, the model can now search the web mid-analysis to check distinctive visual patterns (road infrastructure style, signage) against real reference material, with sources shown so you can verify them yourself | Anthropic or OpenAI, BYOK |
| **Shadow/sun calculator** | Click base → top → shadow tip on the photo itself. Real solar-position trig turns that into a sun elevation angle, then a candidate latitude band | Verified against actual astronomy, not just trusted on sight — see below |
| **Reverse image search** | One-click Google Lens / Yandex / TinEye links | Needs a public URL to the image — can't reverse-search a file sitting only on your disk |
| **Clue log + hypothesis** | Everything above logs itself. Add your own notes. Write your actual reasoning in the hypothesis box | You close the case, not the software |

### The shadow calculator, no hand-waving

A shadow's angle tells you the sun's elevation at that instant. Pair it
with a date and you can back-solve for latitude — but at solar noon
you'll get **two** candidates, mirrored across the equator relative to
where the sun's actually overhead that day. That's not a bug. Elevation
alone can't tell you which side you're standing on — you need a second
clue (season, vegetation, a compass direction in frame) to break the tie.

The math (Cooper's equation for solar declination, then the standard
elevation-angle solve) gets checked against real astronomy before it ever
shipped, not just eyeballed:

- Summer solstice, solar noon, ~90° elevation → resolves to the Tropic of
  Cancer, 23.44°N. Correct.
- Equinox, solar noon, ~90° elevation → resolves to the equator. Correct.

That's why the map draws a **band**, not a pin, for a sun-calc result —
the technique only ever constrains latitude, so drawing anything tighter
would be lying to you with pixels. Narrow it yourself with the other
modules.

One real limitation worth knowing: the click-based measurement assumes
the object and its shadow both sit roughly in the photographed plane.
Heavy perspective distortion throws it off — treat the angle as a solid
estimate, not a lab instrument reading.

### The optional AI hypothesis

By default the vision model only reports what it sees — no location
guess. There's a checkbox, off by default, that also asks it for one.

Why it exists: modern vision models genuinely can geolocate a lot of
photos on their own, especially anything recognizable. Pretending they
can't would just be a different flavor of dishonest. So the option's
there — but for OpenAI specifically, turning it on now gets you
**structured, ranked candidates** instead of one free-text paragraph:
country and region, a confidence level (low/medium/high), the specific
evidence behind each one, and concrete search queries to go verify or
rule it out yourself, each with a one-click search link. Every candidate
still comes back clearly boxed off, tagged as unverified, a lead to
check, not a verdict. It never touches the person-identification
restriction either way — that line doesn't move regardless of this
toggle. Anthropic still returns a single free-text hypothesis for now.

The exact prompt and schema sent to the model live in
`modules/vision_analysis.py` — nothing hidden, go read it.

### Web-search-augmented analysis (OpenAI only)

For the OpenAI provider specifically, vision analysis runs through
OpenAI's Responses API with the `web_search` tool always enabled, not
the older Chat Completions endpoint. The model can decide on its own to
search for whatever distinctive visual pattern it identifies, like a
specific road delineator style or regional infrastructure convention,
against real reference material, instead of answering purely from
training data. This is the same category of thing a human analyst does
by hand (spot something distinctive, go search for it), just automated.

Whenever the model actually cites a source, those sources show up in a
compact footer under the results. That's deliberate: a search-backed
answer is only actually more trustworthy than a blind guess if you can
check what it found. Hiding the sources would make this look more
confident without being more verifiable, which defeats the point.

This is OpenAI-specific for now. Anthropic's provider still runs a
plain (non-search) vision call.

**A real limitation worth knowing about:** giving the model both an
image and its own web-search tool, framed around geolocating a photo,
is sometimes declined outright, even on images a plain (non-search)
vision call handles fine. This seems to be OpenAI being more cautious
about the model autonomously taking an action (searching) than just
describing content, not a bug in how this tool talks to the API. When
that happens, the request automatically falls back to the plain
non-search vision call so the analyst still gets clue extraction
instead of a dead end, and the UI says plainly when that fallback
happened rather than silently changing behavior.

### Setup

```bash
git clone https://github.com/spydirbyte/spy-geoint.git
cd spy-geoint
python3 -m venv venv
source venv/bin/activate       # Windows: venv\Scripts\activate
python3 -m pip install -r requirements.txt
python3 app.py
```

Or Docker:
```bash
docker compose up --build
```

Open **http://127.0.0.1:8060**. New case, upload a photo, work through
the panels. API keys are per-request only — nothing gets stored, nothing
bills on anyone's account but whoever pastes their own key in.

### Structure

```
.
├── app.py                     # Flask backend, case management, routes
├── modules/
│   ├── exif_extract.py
│   ├── vision_analysis.py       # BYOK Anthropic/OpenAI clue extraction
│   ├── sun_calculator.py         # the solar-position math
│   └── reverse_image.py           # link construction, no scraping
├── templates/index.html
├── static/{style.css,app.js}       # includes the click-to-measure canvas
├── Dockerfile / docker-compose.yml
├── requirements.txt
└── data/                             # created at runtime, gitignored
```

### License

MIT — see [LICENSE](LICENSE).
