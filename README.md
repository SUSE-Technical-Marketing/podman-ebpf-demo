# Podman & eBPF Demo

This is a demo for Podman & eBPF running on Linux demonstrating container
lifecycle and communication while tracing it with eBPF.

The aim of the demo is to show a container network traffic between them and be a
bit flashy so that people are drawn to the booth. It shouldn't be overwhelmingly
blinky though. It should visualize individual containers and an event stream
from ebpf next to it.

## Scope

This is a pure tech demo, it **must** be simple. It needs not to be safe to run
publicly, it can do deliberately dangerous stuff^™️. The user being able to click
shouldn't be able to brick the system running the demo but that's it. Also, the
backend should only communicate on localhost and not be open to the
internet. Thus the frontend is assumed to be the only user of the API.

## Tech stack

Backend:
- container lifecycle and traffic tracing with [inspector gadget](https://inspektor-gadget.io/)
- python with aiohttp
- eBPF used via ig for container events:
  * TCP traffic
  * container create, container delete
  * fopen/openat
  * exec
- everything bundled in a container image, either using SLE BCI or openSUSE Tumbleweed
- backend serves API with:
  /events => websocket stream
  /traffic => TCP traffic stream: connect (ID1 + ID2), traffic package (ID1 -> ID2), disconnect (ID1 + ID2)
  POST /container => new container, return ID + IP
  DELETE /container/{id} => delete said container or 404

Frontend:
- vanilla JS, ideally little external dependencies

UI:
- containers are a rectangle, the rectangle shows the container name, the
  container image and the IP address
- TCP connections show up as an arrow, with packets being circles flowing along
  the arrow. Arrows should not intersect with container boxes
- new container appears in best place in the designated element
- text must support bilingual mode with English + local language (Asian
  languages **must** be supported)

possible example UI in design/reference-ui.html (only to be taken as
reference, it uses a Tailwind CDN and is not shipped)

deployed app:
- something like: https://github.com/dockersamples/example-voting-app, but in python and with automatic traffic generation
  ideally, everything built on SLE BCI, e.g. some "image processing app"
  It is only here to generate traffic, nothing else. KIS!


## Deployment

- either on bare metal or from a rootful podman container
- must run on SLE 15 SP7 and later, or openSUSE Tumbleweed
- specific network backend can be mandated
- browser displaying the UI is out of scope


## Running

The demo needs rootful Podman with the `netavark` network backend, a kernel with
BTF and `podman.socket` enabled.

```sh
podman load -i ebpf-demo-offline.tar   # offline booth machine
sudo deploy/start.sh                   # http://127.0.0.1:8080/
sudo deploy/stop.sh
```

`sudo LANG_CODE=ja deploy/start.sh` selects the secondary language
(`sudo LANG_CODE=none deploy/start.sh` disables it; available locales live in
`backend/locales/`). On bare metal install `ig` v0.58.0 and `aiohttp`, then
run `sudo python3 -m backend.app --lang ja`.

Building images and the offline archive:

```sh
make demo-app visualizer
deploy/export-offline.sh
```

Tests: `make test` runs the fixture-driven integration suite without root;
`make smoke` drives a live demo.

If `firewalld` is reloaded while containers run, run `podman network reload --all`.

## Color Scheme

Follow the SUSE branding guide: https://brand.suse.com/design-language#color

Pine
C=65 M=0 Y=35 K=85
#0c322c
R=12 G=50 B=44

White
C=0 M=0 Y=0 K=0
#ffffff
R=255 G=255 B=255

Jungle
C=70 M=0 Y=65 K=0
#30ba78
R=48 G=186 B=120

Fog
C=0 M=0 Y=0 K=7
#efefef
R=239 G=239 B=239

Midnight
C=100 M=85 Y=0 K=30
#192072
R=25 G=32 B=114

Persimmon
C=0 M=60 Y=80 K=0
#fe7c3f
R=254 G=124 B=63

Waterhole
C=90 M=50 Y=0 K=0
#2453ff
R=36 G=83 B=255

Mint
C=40 M=0 Y=30 K=0
#90ebcd
R=144 G=235 B=205
