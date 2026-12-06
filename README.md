# Contour Studio

A CPU-only raster-to-vector workspace for logos and flat-color artwork. It accepts PNG, JPEG and WebP, traces editable SVG paths, and exports SVG, vector PDF, and PNG with a longest side of 2,048, 4,096 or 8,192 pixels. Batch ZIPs contain the format selected in the workspace. Files with the same basename receive numbered suffixes in batch exports.

## Run

Use Python 3.12 and Cairo. On Debian or Ubuntu, the native dependency is `libcairo2`.

```sh
python -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
uvicorn studio.api:app --host 0.0.0.0 --port 8000
```

Open `http://localhost:8000/studio/`. The included sample exercises the same conversion pipeline as uploads.

## Deploy on Render from GitHub

[![Deploy to Render](https://render.com/images/deploy-to-render-button.svg)](https://render.com/deploy?repo=https://github.com/zaitelmadi01-hue/contour-studio)

1. Push the project files to the root of your GitHub repository.
2. In Render, create a Blueprint from that repository. The included `render.yaml` selects a free Docker web service with a health check at `/health`.
3. Review the plan in Render before deploying. After deployment, use the generated service URL with `/studio/`.

The application reads `PORT` and `CONTOUR_WORKERS` from the environment. No API keys are required. Free instances can sleep and restart, and upload history will expire or be lost on restart. Keep one process and one CPU slot on small instances. Measure peak memory and response time with your real logo workload before choosing a commercial compute plan. [Render Free documentation](https://render.com/docs/free) · [Blueprint reference](https://render.com/docs/blueprint-spec)

## Host on PythonAnywhere

The Free account offers one web app with one worker and a monthly renewal. This uses the same conversion engine through a WSGI adapter. [PythonAnywhere free account limits](https://help.pythonanywhere.com/pages/FreeAccountsFeatures)

1. In a PythonAnywhere Bash console, clone this repository and install the Python 3.12 environment:

   ```sh
   git clone https://github.com/zaitelmadi01-hue/contour-studio.git
   cd contour-studio
   python3.12 -m venv .venv
   .venv/bin/pip install -r requirements-pythonanywhere.txt
   .venv/bin/python -c 'from studio.wsgi import application; print("Ready")'
   ```

2. Open **Web → Add a new web app → Manual configuration → Python 3.12**. Set the virtualenv field to `/home/YOUR_USERNAME/contour-studio/.venv`.
3. Open the WSGI configuration file linked on the **Web** page. Replace its contents with:

   ```python
   import sys

   sys.path.insert(0, "/home/YOUR_USERNAME/contour-studio")
   from studio.wsgi import application
   ```

4. Replace `YOUR_USERNAME` with your PythonAnywhere username, save, then select **Reload**. Check the app at your PythonAnywhere hostname and append `/health` to test its health endpoint.

## Architecture

- `studio/engine.py` handles raster decoding, candidate tracing, visual scoring and exports. It has no dependency on accounts or payments.
- `studio/api.py` handles input limits, CPU concurrency, ephemeral results, and downloads. The conversion store is isolated from tracing and HTTP clients use opaque result tokens.
- `studio/static/` is the same-origin browser interface, with no build step or CDN dependency.
- `tests/` contains an end-to-end browser smoke test and a quality benchmark.

Images are processed in memory. The result store retains up to 96 recent results within a 24 MiB SVG cache, with one-hour access expiry and eviction when full. Treat result URLs as private. The MVP limits batches to 12 files, uploads to 12 MB or 24 megapixels, and the trace working side to 2,304 pixels. It uses one CPU slot by default and responds with HTTP 429 when busy.

The multi-tenant extension points are the API boundary and conversion store. Add authentication and ownership checks before accepting account-linked uploads. Introduce a durable database for users, conversion metadata and history, a private object store with short-lived download links, and a job queue for long conversions. Subscription status and usage quotas should be checked before scheduling a job. Keep payment events idempotent and verify webhook signatures before applying billing changes. A separate role-checked admin API can expose operational and billing data. Store credentials in environment variables. Accounts, billing, dashboards and persistent history are future work.

## Tracing choices

| Technology | Evaluation and role |
| --- | --- |
| [VTracer](https://github.com/visioncortex/vtracer) | Implemented. Rust color segmentation and Bézier fitting run on CPU. The pipeline evaluates detail-preserving, palette-constrained and corner-sensitive options, with an additional layered option for transparent inputs. |
| [Potrace](https://potrace.sourceforge.net/potrace.pdf) | Evaluated from its algorithm paper. A strong monochrome-mask option with curve optimization. A color workflow needs separate segmentation and layer/hole handling, so it is a candidate for a future monochrome benchmark. |
| [OpenCV](https://docs.opencv.org/4.x/d3/dc0/group__imgproc__shape.html) | Evaluated contour extraction and simplification. A future geometry detector can help isolate circles and lines. Contours alone require a separate curve-fitting stage. Pillow and NumPy cover the preprocessing and scoring needed here. |
| [StarVector](https://github.com/joanrod/star-vector) | Evaluated as a vision-to-SVG model with 1B and 8B checkpoints. Its model footprint and need for fidelity validation put it beyond the initial CPU service. |
| [DiffVG](https://github.com/BachiLi/diffvg) | Evaluated for differentiable refinement of existing geometry. An iterative pass needs a suitable starting topology and additional compute. |
| [OpenAI vision models](https://developers.openai.com/api/docs/guides/images-vision) | Could help categorize artwork or flag uncertain typography and geometry for review. Exact contour reconstruction would still need deterministic tracing and measurable checks. The MVP makes no model or paid API calls. |

Each candidate is rendered back to pixels and compared with the source using premultiplied color and alpha error plus a path-complexity penalty. A solid-opacity recovery pass estimates region opacity for eligible transparent logos. The resulting SVG contains editable filled paths. Lettering follows pixel contours, so very small text, blur and heavy JPEG ringing can distort it. Continuous alpha gradients and photographs fall outside the flat-logo target. Cutout paths can produce slivers at color boundaries, and complex transparent imagery can lose partial opacity. PNG exports scale the vector into pixels and can still show pixelation at high zoom.

## Verify or benchmark

Run the service, install Playwright for Python and have Chromium available. The smoke test uploads three formats, checks synchronized controls, validates all five individual export choices, opens the ZIP, and checks mobile overflow.

```sh
pip install playwright
CONTOUR_TEST_URL=http://127.0.0.1:8000/studio/ python tests/browser_smoke.py
PYTHONPATH=. python tests/benchmark.py studio/static/sample.png /path/to/logo.png
```

The benchmark reports premultiplied RGBA RMSE at up to 1,200 pixels on the longest side, alpha intersection-over-union at the 50% threshold, path count, path-command count and conversion time. RMSE is normalized to 0–1. White margins can lower the error, and alpha IoU is uninformative on fully opaque fixtures. The evaluation uses a small fixture set and includes no comparison against commercial vectorizers.

### Cloud benchmark

Four rasterized Inner Horizons logo variants were tested at 4,098 × 2,732 pixels. They were generated from existing vector artwork, so these numbers describe clean inputs. The built-in Alpine Peak sample exercises transparency. The fixtures do not measure real-world camera images or badly compressed logos.

| Fixture | Selected trace | Paths | Path commands | RGBA RMSE | Seconds |
| --- | --- | ---: | ---: | ---: | ---: |
| Inner Horizons 01 | Sharp corners | 47 | 862 | 0.0136 | 3.52 |
| Inner Horizons 02 | Flat color | 35 | 1,486 | 0.0197 | 3.49 |
| Inner Horizons 03 | Sharp corners | 64 | 1,332 | 0.0169 | 3.27 |
| Inner Horizons 04 | Flat color | 49 | 1,495 | 0.0179 | 3.26 |
| Alpine Peak | Detail | 6 | 554 | 0.0178 | 0.52 |

The transparent sample reached 0.9936 alpha IoU. A screenshot inspection showed fine seams in the cutout output, especially at shared borders. The current selector balances appearance against the number of editable path commands and cannot guarantee seamless geometry on every input.

A Docker smoke run configured for 0.5 CPU and 512 MiB validated a square 8,192 × 8,192 transparent PNG. Peak RSS was 120.1 MiB in a one-shot process for that sample. This does not measure concurrent traffic or worst-case inputs. The live cloud preview is a separate private preview. Render deployment remains pending.

In a build environment with a custom trusted certificate bundle, pass it as a BuildKit secret with `docker build --secret id=build_ca,src=/path/to/ca-bundle.crt .`. The build uses it for dependency downloads while keeping TLS verification enabled.
