/* GLUTEN voice console.
 *
 * One loop: listen -> transcribe -> ask /api/chat -> speak -> listen again.
 * Chrome, Edge and Android transcribe with the Web Speech API, which gives
 * interim words and needs no upload. Browsers with no recognition (Safari,
 * Firefox) record with MediaRecorder and post the clip to /api/voice/transcribe.
 *
 * TTS is the browser's own speechSynthesis: it has real hi-IN voices and costs
 * nothing. Groq's TTS models are English-only, so a server voice would read
 * Hindi words with an English mouth.
 *
 * Nothing here claims a state it is not in: every label is driven by a real
 * event, and a capability the runtime lacks is reported as missing.
 */
(function () {
    'use strict';

    var SR = window.SpeechRecognition || window.webkitSpeechRecognition;
    var TTS = 'speechSynthesis' in window;
    var HAS_MEDIA = !!(navigator.mediaDevices && navigator.mediaDevices.getUserMedia && window.MediaRecorder);

    var els = {
        orb: document.getElementById('vzOrb'),
        state: document.getElementById('vzState'),
        detail: document.getElementById('vzDetail'),
        caption: document.getElementById('vzCaption'),
        log: document.getElementById('vzLog'),
        mic: document.getElementById('vzMic'),
        handsFree: document.getElementById('vzHandsFree'),
        mute: document.getElementById('vzMute'),
        lang: document.getElementById('vzLang'),
        voice: document.getElementById('vzVoice'),
        engine: document.getElementById('vzEngine'),
        server: document.getElementById('vzServer')
    };

    var state = 'idle';
    var handsFree = false;
    var muted = false;
    var generation = 0;
    var stream = null;
    var audioCtx = null;
    var analyser = null;
    var levelData = null;
    var level = 0;
    var recogniser = null;
    var recorder = null;
    var recChunks = [];
    var abort = null;
    var silenceTimer = null;
    var heardSpeech = false;

    // ---------------------------------------------------------------- state
    function setState(name, detail) {
        state = name;
        if (els.orb) {
            els.orb.dataset.mode = name;
            if (els.orb.parentNode) els.orb.parentNode.dataset.mode = name;
        }
        if (els.state) els.state.textContent = name;
        if (els.detail) els.detail.textContent = detail || '';
        if (els.mic) {
            els.mic.dataset.mode = name;
            els.mic.textContent = name === 'listening' ? 'Stop' : 'Talk';
        }
    }

    // ------------------------------------------------------------- mic level
    function openMic() {
        if (stream) return Promise.resolve(stream);
        if (!HAS_MEDIA) return Promise.reject(new Error('this browser has no microphone capture'));
        return navigator.mediaDevices.getUserMedia({
            audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true }
        }).then(function (s) {
            stream = s;
            var Ctx = window.AudioContext || window.webkitAudioContext;
            audioCtx = new Ctx();
            analyser = audioCtx.createAnalyser();
            analyser.fftSize = 1024;
            audioCtx.createMediaStreamSource(s).connect(analyser);
            levelData = new Uint8Array(analyser.fftSize);
            return s;
        });
    }

    function readLevel() {
        if (!analyser) return 0;
        analyser.getByteTimeDomainData(levelData);
        var sum = 0;
        for (var i = 0; i < levelData.length; i++) {
            var v = (levelData[i] - 128) / 128;
            sum += v * v;
        }
        return Math.min(1, Math.sqrt(sum / levelData.length) * 3.2);
    }

    // ------------------------------------------------------------------ orb
    function drawOrb() {
        var canvas = els.orb;
        if (!canvas || !canvas.getContext) return;
        var ctx = canvas.getContext('2d');
        var dpr = Math.min(2, window.devicePixelRatio || 1);
        var box = canvas.getBoundingClientRect();
        var w = Math.max(1, Math.round(box.width));
        var h = Math.max(1, Math.round(box.height));
        if (canvas.width !== w * dpr || canvas.height !== h * dpr) {
            canvas.width = w * dpr;
            canvas.height = h * dpr;
        }
        ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
        ctx.clearRect(0, 0, w, h);

        var css = getComputedStyle(document.documentElement);
        var accent = css.getPropertyValue('--accent').trim() || '#ff3b30';
        var ember = css.getPropertyValue('--holo-cyan').trim() || '#ff7a3d';
        var t = performance.now() / 1000;

        level += ((state === 'listening' ? readLevel() : 0) - level) * 0.18;
        var breathe = state === 'speaking'
            ? 0.5 + 0.5 * Math.sin(t * 5.2)
            : state === 'thinking'
                ? 0.5 + 0.5 * Math.sin(t * 2.4)
                : 0.5 + 0.5 * Math.sin(t * 1.1);
        var energy = Math.max(level, breathe * (state === 'idle' ? 0.18 : 0.34));

        var cx = w / 2;
        var cy = h / 2;
        var base = Math.min(w, h) * 0.19;
        var core = base * (1 + energy * 0.5);

        var glow = ctx.createRadialGradient(cx, cy, 0, cx, cy, base * 3.1);
        glow.addColorStop(0, hexA(accent, 0.30 + energy * 0.35));
        glow.addColorStop(0.45, hexA(ember, 0.10 + energy * 0.12));
        glow.addColorStop(1, hexA(accent, 0));
        ctx.fillStyle = glow;
        ctx.fillRect(0, 0, w, h);

        ctx.lineWidth = 1;
        for (var r = 0; r < 3; r++) {
            var radius = core * (1.25 + r * 0.42) + energy * 6 * r;
            ctx.beginPath();
            ctx.arc(cx, cy, radius, 0, Math.PI * 2);
            ctx.strokeStyle = hexA(r === 0 ? accent : ember, 0.30 - r * 0.08);
            ctx.stroke();
        }

        var bars = 48;
        for (var i = 0; i < bars; i++) {
            var angle = (i / bars) * Math.PI * 2 - Math.PI / 2;
            var wobble = 0.55 + 0.45 * Math.sin(angle * 3 + t * 2.1);
            var len = core * (0.35 + energy * 1.35 * wobble);
            var x1 = cx + Math.cos(angle) * (core + 6);
            var y1 = cy + Math.sin(angle) * (core + 6);
            var x2 = cx + Math.cos(angle) * (core + 6 + len);
            var y2 = cy + Math.sin(angle) * (core + 6 + len);
            ctx.beginPath();
            ctx.moveTo(x1, y1);
            ctx.lineTo(x2, y2);
            ctx.strokeStyle = hexA(i % 3 === 0 ? ember : accent, 0.16 + energy * 0.5);
            ctx.lineWidth = 2;
            ctx.stroke();
        }

        ctx.beginPath();
        ctx.arc(cx, cy, core, 0, Math.PI * 2);
        ctx.fillStyle = hexA(accent, 0.10 + energy * 0.20);
        ctx.fill();
        ctx.strokeStyle = hexA(accent, 0.55 + energy * 0.35);
        ctx.lineWidth = 1.4;
        ctx.stroke();

        requestAnimationFrame(drawOrb);
    }

    function hexA(hex, alpha) {
        var h = (hex || '').replace('#', '');
        if (h.length === 3) h = h[0] + h[0] + h[1] + h[1] + h[2] + h[2];
        var n = parseInt(h, 16);
        if (isNaN(n)) return 'rgba(255, 59, 48, ' + alpha + ')';
        return 'rgba(' + ((n >> 16) & 255) + ', ' + ((n >> 8) & 255) + ', ' + (n & 255) + ', ' + alpha + ')';
    }

    // ----------------------------------------------------------- transcript
    function bubble(role, text) {
        var row = document.createElement('div');
        row.className = 'vz-line vz-line--' + role;
        var who = document.createElement('span');
        who.className = 'vz-line__who';
        who.textContent = role === 'you' ? 'You' : 'GLUTEN';
        var body = document.createElement('p');
        body.className = 'vz-line__body';
        body.textContent = text;
        row.appendChild(who);
        row.appendChild(body);
        if (els.log) {
            els.log.appendChild(row);
            els.log.scrollTop = els.log.scrollHeight;
        }
        return body;
    }

    function showCaption(text) {
        if (els.caption) els.caption.textContent = text || '';
    }

    // --------------------------------------------------------------- speech
    function langFor(text) {
        var chosen = els.lang ? els.lang.value : 'auto';
        if (chosen && chosen !== 'auto') return chosen;
        return /[\u0900-\u097F]/.test(text) ? 'hi-IN' : 'en-IN';
    }

    function pickVoice(lang) {
        if (!TTS) return null;
        var voices = window.speechSynthesis.getVoices() || [];
        var want = (els.voice && els.voice.value) || 'auto';
        if (want !== 'auto') {
            for (var i = 0; i < voices.length; i++) {
                if (voices[i].name === want) return voices[i];
            }
        }
        var prefix = lang.split('-')[0];
        var exact = null, loose = null;
        for (var j = 0; j < voices.length; j++) {
            var v = voices[j];
            if (!exact && v.lang === lang) exact = v;
            if (!loose && v.lang && v.lang.split('-')[0] === prefix) loose = v;
        }
        return exact || loose || null;
    }

    function chunkText(text) {
        var parts = String(text).split(/(?<=[.!?।\n])\s+/);
        var out = [];
        var buf = '';
        for (var i = 0; i < parts.length; i++) {
            var piece = parts[i];
            if (!piece) continue;
            if ((buf + ' ' + piece).length > 220 && buf) {
                out.push(buf.trim());
                buf = piece;
            } else {
                buf = buf ? buf + ' ' + piece : piece;
            }
        }
        if (buf.trim()) out.push(buf.trim());
        return out.slice(0, 12);
    }

    function stopSpeaking() {
        generation++;
        if (TTS) window.speechSynthesis.cancel();
    }

    function speak(text) {
        if (!text || muted || !TTS) return Promise.resolve();
        var mine = ++generation;
        var chunks = chunkText(text);
        return new Promise(function (resolve) {
            var i = 0;
            function next() {
                if (mine !== generation || i >= chunks.length) return resolve();
                var chunk = chunks[i++];
                var u = new SpeechSynthesisUtterance(chunk);
                var lang = langFor(chunk);
                u.lang = lang;
                u.rate = 1.03;
                var voice = pickVoice(lang);
                if (voice) u.voice = voice;
                u.onend = next;
                u.onerror = next;
                window.speechSynthesis.speak(u);
            }
            setState('speaking', 'speaking the reply');
            next();
        });
    }

    // ----------------------------------------------------------- ask + reply
    function submit(text) {
        if (!text) return;
        if (abort) abort.abort();
        stopSpeaking();
        bubble('you', text);
        showCaption('');
        setState('thinking', 'waiting for the model');

        var pending = bubble('gluten', '…');
        abort = new AbortController();
        var ctrl = abort;

        fetch('/api/chat', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json', 'Accept': 'application/json' },
            body: JSON.stringify({ message: text, autonomous: false }),
            signal: ctrl.signal
        }).then(function (res) {
            if (res.status === 401) {
                window.location.href = '/login';
                throw new Error('not signed in');
            }
            return res.json().then(function (data) {
                if (!res.ok) throw new Error(data.error || ('HTTP ' + res.status));
                return data;
            });
        }).then(function (data) {
            var reply = data.response || data.message || '';
            if (!reply) throw new Error('the model returned an empty reply');
            pending.textContent = reply;
            if (data.provider || data.model) {
                setMeta('reply from ' + (data.provider || 'unknown') + ' / ' + (data.model || 'unknown'));
            }
            return speak(reply).then(afterTurn);
        }).catch(function (err) {
            if (err && err.name === 'AbortError') return;
            pending.textContent = 'Could not answer: ' + (err && err.message ? err.message : err);
            setState('error', String(err && err.message ? err.message : err));
            afterTurn();
        });
    }

    function afterTurn() {
        if (state === 'error') return;
        if (handsFree) {
            setState('listening', 'listening — speak again');
            startListening();
        } else {
            setState('idle', 'ready');
        }
    }

    function setMeta(text) {
        if (els.detail) els.detail.textContent = text;
    }

    // -------------------------------------------------------------- engines
    function startListening() {
        if (!SR) return startRecorder();
        if (recogniser) return;
        var rec = new SR();
        rec.lang = els.lang && els.lang.value !== 'auto' ? els.lang.value : 'hi-IN';
        rec.continuous = true;
        rec.interimResults = true;
        rec.maxAlternatives = 1;
        rec.onresult = function (event) {
            var interim = '';
            var finalText = '';
            for (var i = event.resultIndex; i < event.results.length; i++) {
                var piece = event.results[i][0].transcript;
                if (event.results[i].isFinal) finalText += piece;
                else interim += piece;
            }
            if (interim) {
                showCaption(interim);
                if (state === 'speaking') stopSpeaking();
            }
            if (finalText.trim()) {
                showCaption('');
                submit(finalText.trim());
            }
        };
        rec.onerror = function (event) {
            if (event.error === 'not-allowed' || event.error === 'service-not-allowed') {
                setState('error', 'microphone permission was refused');
                handsFree = false;
                syncToggles();
                return;
            }
            if (event.error === 'no-speech' || event.error === 'aborted') return;
            setState('error', 'recognition error: ' + event.error);
        };
        rec.onend = function () {
            recogniser = null;
            if (handsFree && (state === 'listening')) {
                window.setTimeout(function () {
                    if (handsFree && state === 'listening') startListening();
                }, 260);
            }
        };
        recogniser = rec;
        try {
            rec.start();
            setState('listening', 'listening — speak');
        } catch (err) {
            recogniser = null;
            setState('error', String(err.message || err));
        }
    }

    function stopListening() {
        if (recogniser) {
            try { recogniser.stop(); } catch (e) { /* already stopped */ }
            recogniser = null;
        }
        stopRecorder();
        setState('idle', 'ready');
        showCaption('');
    }

    // MediaRecorder path: no Web Speech API, so record a clip and let the
    // server transcribe it. Silence ends the turn rather than a button, so
    // hands-free still works.
    function startRecorder() {
        openMic().then(function () {
            var type = ['audio/webm;codecs=opus', 'audio/webm', 'audio/mp4', 'audio/ogg']
                .filter(function (t) { return window.MediaRecorder.isTypeSupported(t); })[0];
            recorder = new MediaRecorder(stream, type ? { mimeType: type } : undefined);
            recChunks = [];
            heardSpeech = false;
            recorder.ondataavailable = function (e) { if (e.data && e.data.size) recChunks.push(e.data); };
            recorder.onstop = function () {
                var blob = new Blob(recChunks, { type: (type || 'audio/webm').split(';')[0] });
                recorder = null;
                if (!blob.size) { setState('idle', 'ready'); return; }
                transcribe(blob);
            };
            recorder.start();
            setState('listening', 'recording — pause when done');
            watchSilence();
        }).catch(function (err) {
            setState('error', 'microphone unavailable: ' + (err.message || err));
        });
    }

    function watchSilence() {
        if (silenceTimer) window.clearInterval(silenceTimer);
        var quiet = 0;
        silenceTimer = window.setInterval(function () {
            if (!recorder || recorder.state !== 'recording') return;
            var lvl = readLevel();
            if (lvl > 0.10) { heardSpeech = true; quiet = 0; return; }
            if (!heardSpeech) return;
            quiet += 120;
            if (quiet >= 1500) stopRecorder();
        }, 120);
    }

    function stopRecorder() {
        if (silenceTimer) { window.clearInterval(silenceTimer); silenceTimer = null; }
        if (recorder && recorder.state === 'recording') {
            try { recorder.stop(); } catch (e) { recorder = null; }
        }
    }

    function transcribe(blob) {
        setState('thinking', 'transcribing the clip');
        var form = new FormData();
        form.append('audio', blob, 'clip.webm');
        if (els.lang && els.lang.value !== 'auto') form.append('language', els.lang.value.split('-')[0]);
        fetch('/api/voice/transcribe', { method: 'POST', body: form })
            .then(function (res) {
                if (res.status === 401) {
                    window.location.href = '/login';
                    throw new Error('not signed in');
                }
                return res.json().then(function (data) {
                    if (!res.ok) throw new Error(data.error || ('HTTP ' + res.status));
                    return data;
                });
            })
            .then(function (data) {
                var text = (data.text || '').trim();
                if (!text) {
                    setState('idle', 'heard nothing usable');
                    if (handsFree) { setState('listening', 'listening'); startListening(); }
                    return;
                }
                submit(text);
            })
            .catch(function (err) {
                setState('error', String(err.message || err));
            });
    }

    // ------------------------------------------------------------- controls
    function syncToggles() {
        if (els.handsFree) {
            els.handsFree.setAttribute('aria-pressed', handsFree ? 'true' : 'false');
            els.handsFree.textContent = handsFree ? 'Hands-free: on' : 'Hands-free: off';
        }
        if (els.mute) {
            els.mute.setAttribute('aria-pressed', muted ? 'true' : 'false');
            els.mute.textContent = muted ? 'Muted' : 'Voice on';
        }
    }

    function toggleTalk() {
        if (state === 'listening') {
            handsFree = false;
            syncToggles();
            stopListening();
            return;
        }
        stopSpeaking();
        openMic().then(startListening).catch(function (err) {
            setState('error', 'microphone unavailable: ' + (err.message || err));
        });
    }

    function fillVoices() {
        if (!els.voice || !TTS) return;
        var voices = window.speechSynthesis.getVoices() || [];
        var keep = els.voice.value;
        els.voice.innerHTML = '';
        var auto = document.createElement('option');
        auto.value = 'auto';
        auto.textContent = 'Voice: automatic';
        els.voice.appendChild(auto);
        voices.forEach(function (v) {
            var opt = document.createElement('option');
            opt.value = v.name;
            opt.textContent = v.name + ' · ' + v.lang;
            els.voice.appendChild(opt);
        });
        if (keep) els.voice.value = keep;
    }

    function wire() {
        if (els.mic) els.mic.addEventListener('click', toggleTalk);
        if (els.handsFree) els.handsFree.addEventListener('click', function () {
            handsFree = !handsFree;
            syncToggles();
            if (handsFree && state !== 'listening') {
                openMic().then(startListening).catch(function (err) {
                    setState('error', 'microphone unavailable: ' + (err.message || err));
                });
            } else if (!handsFree && state === 'listening') {
                stopListening();
            }
        });
        if (els.mute) els.mute.addEventListener('click', function () {
            muted = !muted;
            if (muted) stopSpeaking();
            syncToggles();
        });
        if (els.voice) {
            fillVoices();
            if (TTS) window.speechSynthesis.onvoiceschanged = fillVoices;
        }
        document.addEventListener('keydown', function (e) {
            if (e.code === 'Space' && document.activeElement === document.body) {
                e.preventDefault();
                toggleTalk();
            }
        });
    }

    function reportCapabilities() {
        fetch('/api/voice/status', { headers: { Accept: 'application/json' } })
            .then(function (res) { return res.json(); })
            .then(function (data) {
                if (els.server) {
                    els.server.textContent = data.server_stt
                        ? 'server transcription ready (' + data.server_stt_model + ')'
                        : (data.reason || 'server transcription unavailable');
                }
            })
            .catch(function () {
                if (els.server) els.server.textContent = 'voice status unavailable';
            });

        if (els.engine) {
            var parts = [];
            parts.push(SR ? 'browser recognition' : (HAS_MEDIA ? 'record + server recognition' : 'no microphone support'));
            parts.push(TTS ? 'device voice' : 'no voice output');
            els.engine.textContent = parts.join(' · ');
        }
    }

    function boot() {
        if (!SR && !HAS_MEDIA) {
            setState('error', 'this browser cannot capture audio; the Console still takes typed input');
            if (els.mic) els.mic.disabled = true;
        } else {
            setState('idle', 'ready');
        }
        wire();
        reportCapabilities();
        requestAnimationFrame(drawOrb);
        if (TTS) fillVoices();
    }

    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot);
    else boot();
})();
