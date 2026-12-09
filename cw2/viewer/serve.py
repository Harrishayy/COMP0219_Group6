#!/usr/bin/env python3
"""CW2 run viewer: a localhost page, styled like the CW1 bench, for the Pi's recorded tunnel runs.

    python3 viewer/serve.py [--data data/tunnel] [--port 8219]      (from cw2/; standard library only)

It finds every frames_*.csv that track_ball.py --record wrote under --data, pairs each with the tunnel readings
(run_*_aligned.csv or vdas_*.csv) whose times overlap it, and with its video_*.avi + video_*.csv if they are there.
Browsers cannot play the Pi's MJPG .avi, so with ffmpeg on the PATH it makes a playable copy once, beside the .avi
in mp4/. Scores follow demo.score: the nearest camera line within 150 ms of each tunnel line, truth in 2–10 m/s.
"""
import argparse, bisect, csv, glob, json, math, os, re, shutil, subprocess, sys, threading, time
from http.server import ThreadingHTTPServer, SimpleHTTPRequestHandler
from urllib.parse import urlparse, unquote

HERE = os.path.dirname(os.path.abspath(__file__))
STATIC = os.path.join(HERE, 'static')
VIDEO_FPS = 60          # playable copies show frame n at n / 60 s; the page maps n to the Pi clock
SCORED = (2.0, 10.0)
PAIR_S = 0.150

# What we know about particular recordings that the files do not say. Times are seconds into the recording.
NOTES = {
    '20261209_161431': {'name': 'Run 1', 'lost_after': 248.7,
                        'note': 'Tracking is invalid after 16:18:40: a stray click in the preview reset the ball colour.'},
    '20261209_162406': {'name': 'Run 2', 'note': 'Zeroed with the VDAS at −5.4 Pa: the fan was probably still turning.'},
    '20261209_162202': {'name': 'Short run', 'note': 'Before refocusing; the ball rested about 10 mm off its run 1 position.'},
    '20261209_161114': {'name': 'Early run'},
    '20261209_160825': {'name': 'First run', 'note': 'Camera framed wide (0.47 mm per px).'},
}


def read_rows(path):
    with open(path, newline='') as f:
        lines = [l for l in f if l.strip() and not l.startswith('#')]
    return list(csv.DictReader(lines))


def header(path):
    with open(path) as f:
        for line in f:
            if line.startswith('# track_ball'):
                return {k: v for k, v in (kv.split('=', 1) for kv in line[2:].split()[1:] if '=' in kv)}
            if not line.startswith(('#', 'time')):
                break
    return {}


def num(s):
    try:
        return float(s)
    except (TypeError, ValueError):
        return math.nan


class Library:
    """Every recording under the data folder, read on demand and cached by file time."""

    def __init__(self, root):
        self.root = os.path.abspath(root)
        self.cache = {}
        self.converting = set()
        self.lock = threading.Lock()

    def scan(self):
        runs = {}
        for p in sorted(glob.glob(os.path.join(self.root, '**', 'frames_*.csv'), recursive=True)):
            stamp = os.path.basename(p)[7:-4]
            d = os.path.dirname(p)
            has_video = os.path.exists(os.path.join(d, f'video_{stamp}.csv'))
            rank = has_video + 2 * os.path.exists(os.path.join(d, f'video_{stamp}.avi')) \
                + 4 * os.path.exists(os.path.join(d, 'mp4', f'video_{stamp}.mp4'))
            if stamp not in runs or rank > runs[stamp]['rank']:
                runs[stamp] = {'stamp': stamp, 'dir': d, 'frames': p, 'has_video': has_video, 'rank': rank}
        truth = []
        for p in glob.glob(os.path.join(self.root, '**', 'run_*_aligned.csv'), recursive=True) + \
                glob.glob(os.path.join(self.root, '**', 'vdas_*.csv'), recursive=True):
            truth.append(p)
        return runs, truth

    def truth_rows(self, files, t0, t1):
        out, seen = [], set()
        for p in files:
            for r in read_rows(p):
                t = num(r.get('timestamp_epoch'))
                if not (t0 - 2 <= t <= t1 + 2) or round(t, 3) in seen:
                    continue
                seen.add(round(t, 3))
                v = num(r.get('ground_truth_mps'))
                raw, cor = num(r.get('pa_raw')), num(r.get('pa_corrected'))
                out.append((t, v, raw - cor if math.isfinite(raw) and math.isfinite(cor) else math.nan, os.path.basename(p)))
        out.sort()
        return out

    def mp4_path(self, run):
        return os.path.join(run['dir'], 'mp4', f"video_{run['stamp']}.mp4")

    def video_state(self, run):
        avi = os.path.join(run['dir'], f"video_{run['stamp']}.avi")
        mp4 = self.mp4_path(run)
        if os.path.exists(mp4) and not os.path.exists(mp4 + '.part'):
            return 'ready'
        if not os.path.exists(avi):
            return 'missing' if run['has_video'] else 'none'
        if not shutil.which('ffmpeg'):
            return 'no-ffmpeg'
        self.convert(run, avi, mp4)
        return 'converting'

    def convert(self, run, avi, mp4):
        with self.lock:
            if mp4 in self.converting:
                return
            self.converting.add(mp4)

        def job():
            os.makedirs(os.path.dirname(mp4), exist_ok=True)
            tmp = mp4[:-4] + '.tmp.mp4'
            open(mp4 + '.part', 'w').close()
            cmd = ['ffmpeg', '-nostdin', '-v', 'error', '-y', '-i', avi, '-vf', f'setpts=N/{VIDEO_FPS}/TB,hqdn3d=3:3:6:6',
                   '-r', str(VIDEO_FPS), '-fps_mode', 'cfr', '-c:v', 'libx264', '-preset', 'medium', '-crf', '25', '-g', '30',
                   '-pix_fmt', 'yuv420p', '-an', '-movflags', '+faststart', tmp]
            ok = subprocess.run(cmd).returncode == 0
            if ok:
                os.replace(tmp, mp4)
            os.remove(mp4 + '.part')
            with self.lock:
                self.converting.discard(mp4)
            print(('made ' if ok else 'ffmpeg failed on ') + os.path.relpath(mp4 if ok else avi), flush=True)

        threading.Thread(target=job, daemon=True).start()

    def load(self, stamp):
        runs, truth_files = self.scan()
        run = runs.get(stamp)
        if not run:
            return None
        key = (stamp, os.path.getmtime(run['frames']))
        if key in self.cache:
            data = dict(self.cache[key])
            data['video'] = self.video_state(run)
            return data
        h = header(run['frames'])
        rows = read_rows(run['frames'])
        t0, t1 = num(rows[0]['time_epoch']), num(rows[-1]['time_epoch'])
        times, speeds, lost = [], [], 0
        bins = {}
        for r in rows:
            t, v = num(r['time_epoch']), num(r.get('speed_mps'))
            x = num(r.get('x_px'))
            if not (math.isfinite(v) and math.isfinite(x)):
                lost += 1
                continue
            times.append(t)
            speeds.append(v)
            k = int((t - t0) / 0.05)
            b = bins.setdefault(k, [0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0])
            b[0] += 1
            for i, col in enumerate(('speed_mps', 'shift_mm', 'x_px', 'y_px', 'r_px', 'uncertainty_mps'), 1):
                val = num(r.get(col))
                b[i] += val if math.isfinite(val) else 0.0
        cam = [[round(k * 0.05, 2)] + [round(b[i] / b[0], 3 if i in (1, 6) else 2) for i in range(1, 7)]
               for k, b in sorted(bins.items())]
        tr = self.truth_rows(truth_files, t0, t1)
        meta = NOTES.get(stamp, {})
        cut = t0 + meta['lost_after'] if 'lost_after' in meta else t1 + 1

        def score(lag):
            errs, pairs = [], []
            for t, v, _, _ in tr:
                if not (SCORED[0] <= v <= SCORED[1]) or t - lag > cut:
                    continue
                i = bisect.bisect_left(times, t - lag)
                best = min((j for j in (i - 1, i) if 0 <= j < len(times)), key=lambda j: abs(times[j] - (t - lag)), default=None)
                if best is None or abs(times[best] - (t - lag)) > PAIR_S:
                    continue
                errs.append(speeds[best] - v)
                pairs.append((speeds[best], v))
            if not errs:
                return None
            n = len(errs)
            mse = sum(e * e for e in errs) / n
            bias = sum(errs) / n
            sd = math.sqrt(max(0.0, mse - bias * bias))
            g = sum(c * v for c, v in pairs) / sum(c * c for c, v in pairs)
            mse_g = sum((g * c - v) ** 2 for c, v in pairs) / n
            bands = []
            for lo in range(2, 10, 2):
                e = [c - v for c, v in pairs if lo <= v < lo + 2 or (lo == 8 and v == 10)]
                if e:
                    bands.append({'lo': lo, 'hi': lo + 2, 'n': len(e), 'bias': sum(e) / len(e),
                                  'rms': math.sqrt(sum(x * x for x in e) / len(e))})
            return {'n': n, 'mse': mse, 'bias': bias, 'sd': sd, 'gain': g, 'mse_gain': mse_g, 'lag': lag, 'bands': bands}

        as_logged = score(0.0)
        lags = [s for s in (score(l / 20) for l in range(-20, 21)) if s]
        best_lag = min(lags, key=lambda s: s['mse']) if lags else None
        zeros = [z for t, v, z, _ in tr if math.isfinite(z)]
        vmap, vframes = [], 0
        vcsv = os.path.join(run['dir'], f'video_{stamp}.csv')
        if os.path.exists(vcsv):
            vr = read_rows(vcsv)
            vframes = len(vr)
            vmap = [[int(r['frame']), round(num(r['time_epoch']) - t0, 3)] for r in vr[::6]]
            vmap.append([int(vr[-1]['frame']), round(num(vr[-1]['time_epoch']) - t0, 3)])
        names = {f for *_, f in tr}
        by_name = {}
        for p in sorted(truth_files, key=lambda p: os.path.dirname(p) != run['dir']):
            by_name.setdefault(os.path.basename(p), p)
        files = [run['frames']] + [by_name[n] for n in sorted(names) if n in by_name]
        for ext in ('csv', 'avi'):
            p = os.path.join(run['dir'], f'video_{stamp}.{ext}')
            if os.path.exists(p):
                files.append(p)
        data = {
            'stamp': stamp, 'name': meta.get('name', ''), 'note': meta.get('note', ''), 'lost_after': meta.get('lost_after'),
            't0': t0, 'dur': round(t1 - t0, 2), 'frames': len(rows), 'lost_frames': lost, 'header': h,
            'fps': round(len(rows) / (t1 - t0), 1) if t1 > t0 else 0,
            'vframes': vframes, 'vmap': vmap, 'video_fps': VIDEO_FPS,
            'truth_files': sorted({f for *_, f in tr}),
            'truth': [[round(t - t0, 2), round(v, 3)] for t, v, _, _ in tr],
            'scored_s': round(sum(1 for t, v, _, _ in tr if SCORED[0] <= v <= SCORED[1] and t <= cut) * 0.25, 1),
            'vdas_zero': round(sorted(zeros)[len(zeros) // 2], 2) if zeros else None,
            'score': as_logged, 'score_lag': best_lag, 'cam': cam,
            'files': [{'path': os.path.relpath(p, os.path.dirname(HERE)), 'bytes': os.path.getsize(p)} for p in files],
        }
        self.cache[key] = data
        out = dict(data)
        out['video'] = self.video_state(run)
        return out

    def summary(self):
        runs, _ = self.scan()
        out = []
        for stamp in sorted(runs, reverse=True):
            d = self.load(stamp)
            keep = {k: d[k] for k in ('stamp', 'name', 'note', 't0', 'dur', 'frames', 'lost_frames', 'fps', 'vframes', 'header',
                                      'truth_files', 'scored_s', 'vdas_zero', 'score', 'score_lag', 'video', 'lost_after')}
            step = max(1, len(d['cam']) // 240)
            keep['spark'] = [[c[0], c[1]] for c in d['cam'][::step]]
            keep['spark_truth'] = d['truth'][::max(1, len(d['truth']) // 240)]
            out.append(keep)
        return out


class Handler(SimpleHTTPRequestHandler):
    lib = None

    def __init__(self, *a, **k):
        super().__init__(*a, directory=STATIC, **k)

    def log_message(self, fmt, *args):
        pass

    def end_headers(self):
        if not self.path.startswith('/video/'):
            self.send_header('Cache-Control', 'no-cache')   # a reload always shows the page as it is on disk
        super().end_headers()

    def send_json(self, obj, code=200):
        body = json.dumps(obj, allow_nan=False, default=str, separators=(',', ':')).encode()
        self.send_response(code)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = unquote(urlparse(self.path).path)
        try:
            if path == '/api/runs':
                return self.send_json({'root': os.path.relpath(self.lib.root, os.path.dirname(HERE)), 'runs': clean(self.lib.summary())})
            m = re.fullmatch(r'/api/run/(\d{8}_\d{6})', path)
            if m:
                d = self.lib.load(m.group(1))
                return self.send_json(clean(d)) if d else self.send_json({'error': 'no such run'}, 404)
            m = re.fullmatch(r'/video/(\d{8}_\d{6})\.mp4', path)
            if m:
                runs, _ = self.lib.scan()
                run = runs.get(m.group(1))
                p = run and self.lib.mp4_path(run)
                if not p or not os.path.exists(p) or os.path.exists(p + '.part'):
                    return self.send_error(404)
                return self.send_file_range(p, 'video/mp4')
        except (BrokenPipeError, ConnectionResetError):
            return
        return super().do_GET()

    def send_file_range(self, p, ctype):
        size = os.path.getsize(p)
        start, end = 0, size - 1
        rng = self.headers.get('Range')
        m = rng and re.fullmatch(r'bytes=(\d*)-(\d*)', rng.strip())
        if m:
            if m.group(1):
                start = int(m.group(1))
                end = int(m.group(2)) if m.group(2) else end
            else:
                start = max(0, size - int(m.group(2)))
            end = min(end, size - 1)
            self.send_response(206)
            self.send_header('Content-Range', f'bytes {start}-{end}/{size}')
        else:
            self.send_response(200)
        self.send_header('Content-Type', ctype)
        self.send_header('Accept-Ranges', 'bytes')
        self.send_header('Content-Length', str(end - start + 1))
        self.end_headers()
        with open(p, 'rb') as f:
            f.seek(start)
            left = end - start + 1
            while left > 0:
                chunk = f.read(min(1 << 20, left))
                if not chunk:
                    break
                self.wfile.write(chunk)
                left -= len(chunk)


def clean(o):
    """NaN and infinity are not JSON: send them as null."""
    if isinstance(o, float):
        return o if math.isfinite(o) else None
    if isinstance(o, dict):
        return {k: clean(v) for k, v in o.items()}
    if isinstance(o, list):
        return [clean(v) for v in o]
    return o


def main():
    cw2 = os.path.dirname(HERE)
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('--data', default=os.path.join(cw2, 'data', 'tunnel'), help='folder searched for frames_*.csv')
    ap.add_argument('--port', type=int, default=8219)
    ap.add_argument('--host', default='127.0.0.1')
    a = ap.parse_args()
    Handler.lib = Library(a.data)
    runs, _ = Handler.lib.scan()
    print(f'{len(runs)} recordings under {os.path.relpath(Handler.lib.root)}', flush=True)
    if not shutil.which('ffmpeg'):
        print('ffmpeg not found: videos will not play until it is installed (brew install ffmpeg).', flush=True)
    srv = ThreadingHTTPServer((a.host, a.port), Handler)
    print(f'CW2 run viewer on http://localhost:{a.port}/  (Ctrl+C to stop)', flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == '__main__':
    main()
