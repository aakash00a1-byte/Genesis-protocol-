/* GLUTEN voice console.
 *
 * One loop: listen -> transcribe -> stream a spoken reply -> listen again.
 * Chrome, Edge and Android transcribe with the Web Speech API, which gives
 * interim words and needs no upload. Browsers with no recognition (Safari,
 * Firefox) record with MediaRecorder and post the clip to /api/voice/transcribe.
 *
 * Replies prefer the configured Gemini expressive TTS voice. Edge Neural TTS
 * is the no-key server fallback; device speechSynthesis is the offline fallback.
 * Recognition remains browser-first, with server transcription where needed.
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
        speed: document.getElementById('vzSpeed'),
        preview: document.getElementById('vzPreview'),
        typeForm: document.getElementById('vzType'),
        typeInput: document.getElementById('vzTypeInput'),
        server: document.getElementById('vzServer')
    };

    var state = 'idle';
    // A voice assistant keeps listening after it answers. Off by default,
    // every turn needed a tap, which is what made this feel like a chat.
    var handsFree = true;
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
    var songAudio = null;
    var silenceTimer = null;
    var heardSpeech = false;
    var heard = '';
    var emptyRuns = 0;
    var captureRetried = false;
    // Hands-free listens again as soon as the reply ends, so on a speaker the
    // microphone can pick up the tail of that reply and send it back as if the
    // user had said it. The assistant then answers itself, forever.
    var lastSpoken = '';
    var lastSpokenAt = 0;
    // A value of 'neural:<id>' plays a human-sounding clip from the server;
    // 'device:<name>' uses the phone's own synthesis, which is the offline
    // fallback and what plays if the server path fails.
    var neuralBroken = false;
    var neuralAudio = null;           // best transcript of the open turn
    var turnSubmitted = false;
    var srBroken = false;     // this browser cannot reach its speech service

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

    // Holding a getUserMedia stream while SpeechRecognition starts is what broke
    // voice on Android: the page already had the microphone, so the recogniser
    // heard silence, ended, and hands-free restarted it - the mic indicator
    // blinked on and off and nothing was ever transcribed. The stream is only
    // for the recorder path and the level meter, so it is closed before the
    // recogniser runs and whenever listening stops.
    function releaseMic() {
        if (stream) {
            try {
                stream.getTracks().forEach(function (track) { track.stop(); });
            } catch (e) { /* already stopped */ }
            stream = null;
        }
        if (audioCtx) {
            try { audioCtx.close(); } catch (e) { /* already closed */ }
            audioCtx = null;
        }
        analyser = null;
        levelData = null;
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

    // A phone offers several voices for the same language and the first match
    // is often the oldest one, which is what made the assistant sound like a
    // 2010 GPS. Prefer the modern engines by name, then a cloud voice (the
    // network ones are the good ones on Android), then a local one.
    var QUALITY_VOICE = /google|natural|neural|premium|enhanced|wavenet|siri/i;

    function pickVoice(lang) {
        if (!TTS) return null;
        var voices = window.speechSynthesis.getVoices() || [];
        var want = (els.voice && els.voice.value) || 'auto';
        if (want.indexOf('device:') === 0) {
            var named = want.slice(7);
            for (var i = 0; i < voices.length; i++) {
                if (voices[i].name === named) return voices[i];
            }
        }
        var prefix = lang.split('-')[0];
        var best = null;
        var bestScore = -1;
        for (var k = 0; k < voices.length; k++) {
            var v = voices[k];
            var exact = v.lang === lang;
            var loose = v.lang && v.lang.split('-')[0] === prefix;
            if (!exact && !loose) continue;
            var score = exact ? 10 : 5;
            if (QUALITY_VOICE.test(v.name || '')) score += 4;
            if (v.localService === false) score += 2;
            if (score > bestScore) { bestScore = score; best = v; }
        }
        return best;
    }

    function speechRate() {
        var want = parseFloat((els.speed && els.speed.value) || '');
        return isFinite(want) && want > 0.4 && want < 2 ? want : 1;
    }

    // Sentence splitting is done by hand rather than with a lookbehind: Safari
    // before 16.4 throws on lookbehind while parsing, which would take the whole
    // file down on the very browser that needs the server path.
    function splitSentences(text) {
        var out = [];
        var buf = '';
        for (var i = 0; i < text.length; i++) {
            var ch = text.charAt(i);
            buf += ch;
            if (/[.!?।\n]/.test(ch)) {
                var next = text.charAt(i + 1);
                if (!next || /\s/.test(next)) {
                    if (buf.trim()) out.push(buf.trim());
                    buf = '';
                }
            }
        }
        if (buf.trim()) out.push(buf.trim());
        return out;
    }

    // Everything up to the last finished sentence, plus the partial tail. The
    // tail stays buffered because the next chunk of the stream may continue it.
    function takeSentences(buffer) {
        var cut = -1;
        for (var i = 0; i < buffer.length; i++) {
            if (/[.!?।\n]/.test(buffer.charAt(i))) {
                var next = buffer.charAt(i + 1);
                if (!next || /\s/.test(next)) cut = i;
            }
        }
        if (cut < 0) return { sentences: [], rest: buffer };
        return {
            sentences: splitSentences(buffer.slice(0, cut + 1)),
            rest: buffer.slice(cut + 1)
        };
    }

    function chunkText(text) {
        var parts = splitSentences(String(text));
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
        if (neuralAudio) {
            try { neuralAudio.pause(); } catch (e) { /* already stopped */ }
            neuralAudio = null;
        }
        if (songAudio) {
            try { songAudio.pause(); } catch (e) { /* already stopped */ }
            songAudio = null;
        }
    }

    function chosenNeuralVoice() {
        var want = (els.voice && els.voice.value) || '';
        if (want.indexOf('neural:') === 0) return want.slice(7);
        return '';
    }

    function useNeural() {
        return !neuralBroken && !muted && !!chosenNeuralVoice();
    }

    // One clip per sentence, fetched as the sentence is written, so the first
    // sentence starts while the model is still writing the rest.
    function playNeural(chunk) {
        return fetch('/api/voice/tts', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                text: chunk,
                voice: chosenNeuralVoice(),
                rate: speechRate()
            })
        }).then(function (res) {
            if (!res.ok) throw new Error('tts ' + res.status);
            return res.blob();
        }).then(function (blob) {
            return new Promise(function (resolve, reject) {
                var url = URL.createObjectURL(blob);
                var audio = new Audio(url);
                neuralAudio = audio;
                audio.onended = function () { URL.revokeObjectURL(url); resolve(); };
                audio.onerror = function () { URL.revokeObjectURL(url); reject(new Error('audio failed')); };
                setState('speaking', 'speaking the reply');
                var played = audio.play();
                if (played && played.catch) played.catch(reject);
            });
        });
    }

    function speakWithDevice(chunk) {
        return new Promise(function (resolve) {
            if (!TTS) return resolve();
            var u = new SpeechSynthesisUtterance(chunk);
            var lang = langFor(chunk);
            u.lang = lang;
            // 1.03 was brisk. A calm rate is most of what makes a voice sound
            // like an assistant rather than an announcement.
            u.rate = speechRate();
            u.pitch = 1;
            var voice = pickVoice(lang);
            if (voice) u.voice = voice;
            u.onend = function () { resolve(); };
            u.onerror = function () { resolve(); };
            setState('speaking', 'speaking the reply');
            window.speechSynthesis.speak(u);
        });
    }

    // A speaker that takes text as it arrives. The reply is streamed a sentence
    // at a time, so the first sentence is audible while the model is still
    // writing the second; speaking only after the whole reply landed added the
    // entire generation time to the pause.
    function makeSpeaker() {
        var mine = ++generation;
        var queue = [];
        var ended = false;
        var busy = false;
        var resolveAll;
        var done = new Promise(function (resolve) { resolveAll = resolve; });

        function pump() {
            if (mine !== generation) { queue.length = 0; resolveAll(); return; }
            if (muted || (!TTS && !useNeural())) { queue.length = 0; if (ended) resolveAll(); return; }
            if (!queue.length) {
                busy = false;
                if (ended) resolveAll();
                return;
            }
            var chunk = queue.shift();
            busy = true;
            if (useNeural()) {
                playNeural(chunk).catch(function () {
                    // A failed clip must never cost the answer: say this
                    // sentence with the device voice and stop asking.
                    neuralBroken = true;
                    return speakWithDevice(chunk);
                }).then(function () {
                    if (mine === generation) pump();
                });
                return;
            }
            speakWithDevice(chunk).then(function () {
                if (mine === generation) pump();
            });
        }

        return {
            push: function (text) {
                var clean = stripMarkup(text);
                if (!clean) return;
                // Long sentences are split so one utterance cannot hold the
                // whole turn; short ones go out whole and start sooner.
                var pieces = chunkText(clean);
                for (var i = 0; i < pieces.length; i++) queue.push(pieces[i]);
                if (!busy) pump();
            },
            end: function () { ended = true; if (!busy) pump(); },
            done: done
        };
    }

    // The model is asked for plain speech, but a stray marker must not be read
    // out as "asterisk asterisk".
    function stripMarkup(text) {
        return String(text || '')
            .replace(/[*_`#>]+/g, '')
            .replace(/\[(.*?)\]\((.*?)\)/g, '$1')
            .replace(/\s+/g, ' ')
            .trim();
    }

    function echoOfReply(text) {
        if (!lastSpoken || !text) return false;
        if (Date.now() - lastSpokenAt > 8000) return false;
        var said = text.toLowerCase().replace(/[^a-z0-9\u0900-\u097F ]+/g, ' ').replace(/\s+/g, ' ').trim();
        var spoke = lastSpoken.toLowerCase().replace(/[^a-z0-9\u0900-\u097F ]+/g, ' ').replace(/\s+/g, ' ').trim();
        if (said.length < 6) return false;
        return spoke.indexOf(said) !== -1 || said.indexOf(spoke) !== -1;
    }

    function speak(text) {
        var speaker = makeSpeaker();
        speaker.push(text);
        speaker.end();
        return speaker.done;
    }

    // ----------------------------------------------------------- ask + reply
    // The reply streams from /api/voice/chat, one sentence at a time, and each
    // sentence is handed to the speaker the moment it is complete. Speaking
    // only after the whole reply arrived put the entire generation time in
    // front of the first word.
    // Ordering and asking are the same act, so one spoken turn is offered to the
    // command layer first. A command is read back and needs a "haan" before it
    // acts; anything else falls through to the model as before.
    function submit(text) {
        if (!text) return;
        if (echoOfReply(text)) return;
        if (abort) abort.abort();
        stopSpeaking();
        bubble('you', text);
        showCaption('');
        setState('thinking', 'checking for a command');

        fetch('/api/voice/command', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ text: text })
        }).then(function (res) {
            return res.ok ? res.json() : { handled: false };
        }).then(function (res) {
            if (!res || !res.handled || !res.reply) return false;
            lastSpoken = res.reply;
            lastSpokenAt = Date.now();
            bubble('gluten', res.reply);
            setMeta('command: ' + (res.kind || 'ok'));
            if (res.kind === 'sing') {
                // The song is the reply: fetch it, play it, and show the words.
                return singSong(res.topic || '').then(function () { return true; });
            }
            return speak(res.reply).then(function () { return true; });
        }).catch(function () {
            return false;
        }).then(function (handled) {
            if (handled) afterTurn();
            else askModel(text);
        });
    }


    function singSong(topic) {
        setState('thinking', 'writing a song');
        return fetch('/api/voice/sing', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ topic: topic })
        }).then(function (res) {
            return res.json().then(function (body) { return { ok: res.ok, body: body }; });
        }).then(function (r) {
            var body = r.body || {};
            if (!r.ok || !body.ok) {
                var why = body.error || 'gaana nahi ban paya';
                bubble('gluten', why);
                lastSpoken = why;
                lastSpokenAt = Date.now();
                return speak(why);
            }
            if (body.lyrics) bubble('gluten', body.lyrics);
            setMeta('song: ' + (body.note || 'chhota gaana'));
            return playWav(body.audio, body.mime || 'audio/wav');
        }).catch(function () {
            var why = 'Gaana banane me dikkat aa gayi.';
            bubble('gluten', why);
            return speak(why);
        });
    }

    function playWav(b64, mime) {
        stopSpeaking();
        var bin = atob(b64 || '');
        var bytes = new Uint8Array(bin.length);
        for (var i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
        var url = URL.createObjectURL(new Blob([bytes], { type: mime }));
        return new Promise(function (resolve) {
            var audio = new Audio(url);
            songAudio = audio;
            audio.onended = function () { URL.revokeObjectURL(url); resolve(); };
            audio.onerror = function () { URL.revokeObjectURL(url); resolve(); };
            audio.play().catch(function () { resolve(); });
        });
    }

    function askModel(text) {
        setState('thinking', 'waiting for the model');

        var pending = bubble('gluten', '…');
        abort = new AbortController();
        var ctrl = abort;

        var speaker = makeSpeaker();
        var shown = '';
        var tail = '';

        function feed(delta) {
            shown += delta;
            pending.textContent = shown;
            tail += delta;
            var split = takeSentences(tail);
            tail = split.rest;
            for (var i = 0; i < split.sentences.length; i++) speaker.push(split.sentences[i]);
        }

        streamReply(text, ctrl.signal, feed).then(function (meta) {
            if (meta && (meta.provider || meta.model)) {
                setMeta('reply from ' + (meta.provider || 'unknown') + ' / ' + (meta.model || 'unknown'));
            }
            if (!shown.trim()) throw new Error('the model returned an empty reply');
            lastSpoken = shown;
            lastSpokenAt = Date.now();
            if (tail.trim()) speaker.push(tail);
            speaker.end();
            return speaker.done;
        }).then(afterTurn).catch(function (err) {
            if (err && err.name === 'AbortError') return;
            pending.textContent = 'Could not answer: ' + (err && err.message ? err.message : err);
            setState('error', String(err && err.message ? err.message : err));
            afterTurn();
        });
    }

    function streamReply(text, signal, onDelta) {
        return fetch('/api/voice/chat', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json', 'Accept': 'text/event-stream' },
            body: JSON.stringify({ message: text }),
            signal: signal
        }).then(function (res) {
            if (res.status === 401) {
                window.location.href = '/login';
                throw new Error('not signed in');
            }
            if (!res.ok || !res.body || !res.body.getReader) return wholeReply(text, signal, onDelta);
            return readStream(res.body, onDelta);
        }, function (err) {
            if (err && err.name === 'AbortError') throw err;
            return wholeReply(text, signal, onDelta);
        });
    }

    function readStream(body, onDelta) {
        var reader = body.getReader();
        var decoder = new TextDecoder();
        var buffered = '';
        var meta = {};

        function step() {
            return reader.read().then(function (chunk) {
                if (chunk.done) return meta;
                buffered += decoder.decode(chunk.value, { stream: true });
                var at;
                while ((at = buffered.indexOf('\n\n')) >= 0) {
                    var frame = buffered.slice(0, at);
                    buffered = buffered.slice(at + 2);
                    var lines = frame.split('\n');
                    for (var i = 0; i < lines.length; i++) {
                        var line = lines[i];
                        if (line.indexOf('data:') !== 0) continue;
                        var payload;
                        try { payload = JSON.parse(line.slice(5).trim()); } catch (e) { continue; }
                        if (payload.error) throw new Error(payload.error);
                        if (payload.delta) onDelta(payload.delta);
                        if (payload.done) meta = { provider: payload.provider, model: payload.model };
                    }
                }
                return step();
            });
        }
        return step();
    }

    // An older deployment, or a stream that never opened, still answers: this is
    // the plain endpoint, delivered as one delta.
    function wholeReply(text, signal, onDelta) {
        return fetch('/api/chat', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json', 'Accept': 'application/json' },
            body: JSON.stringify({ message: text, autonomous: false }),
            signal: signal
        }).then(function (res) {
            if (res.status === 401) {
                window.location.href = '/login';
                throw new Error('not signed in');
            }
            return res.json().then(function (data) {
                if (!res.ok) throw new Error(data.error || ('HTTP ' + res.status));
                var reply = data.response || data.message || '';
                if (reply) onDelta(reply);
                return { provider: data.provider, model: data.model };
            });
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
        if (!SR || srBroken) return startRecorder();
        if (recogniser) return;
        releaseMic();
        var rec = new SR();
        rec.lang = els.lang && els.lang.value !== 'auto' ? els.lang.value : 'hi-IN';
        // Chrome on Android ends the session after the first pause whatever
        // `continuous` says, and sometimes never marks a result final. Ask for
        // the non-continuous mode there and rely on onend to finish the turn.
        var coarse = window.matchMedia && window.matchMedia('(pointer: coarse)').matches;
        rec.continuous = !coarse;
        rec.interimResults = true;
        rec.maxAlternatives = 1;
        heard = '';
        turnSubmitted = false;
        rec.onresult = function (event) {
            var interim = '';
            var finalText = '';
            for (var i = event.resultIndex; i < event.results.length; i++) {
                var piece = event.results[i][0].transcript;
                if (event.results[i].isFinal) finalText += piece;
                else interim += piece;
            }
            if (interim) {
                heard = interim;
                showCaption(interim);
                if (state === 'speaking') stopSpeaking();
            }
            if (interim || finalText.trim()) {
                emptyRuns = 0;
                captureRetried = false;
            }
            if (finalText.trim()) {
                heard = finalText.trim();
                showCaption('');
                turnSubmitted = true;
                submit(heard);
            }
        };
        rec.onerror = function (event) {
            if (event.error === 'not-allowed') {
                setState('error', 'microphone permission was refused — allow the mic, or type below');
                handsFree = false;
                syncToggles();
                return;
            }
            if (event.error === 'no-speech' || event.error === 'aborted') return;
            // The browser has the API but cannot reach its speech service
            // (no Google services, blocked network, unsupported language).
            // Record a clip and let the server transcribe it instead of
            // dead-ending the turn.
            // audio-capture usually means the microphone was busy - often with
            // this page's own stream - so free it and try once more before
            // giving up on browser recognition.
            if (event.error === 'audio-capture' && !captureRetried) {
                captureRetried = true;
                recogniser = null;
                releaseMic();
                setState('listening', 'microphone was busy — trying once more');
                window.setTimeout(function () {
                    if (state === 'listening') startListening();
                }, 400);
                return;
            }
            if (event.error === 'network' || event.error === 'service-not-allowed' ||
                event.error === 'audio-capture' || event.error === 'language-not-supported') {
                srBroken = true;
                recogniser = null;
                setState('listening', 'browser recognition unavailable — recording instead');
                startRecorder();
                return;
            }
            setState('error', 'recognition error: ' + event.error);
        };
        rec.onend = function () {
            recogniser = null;
            // A turn that only ever produced interim words still has to be
            // answered: this is the common Android outcome.
            if (!turnSubmitted && heard.trim() && state !== 'thinking') {
                var text = heard.trim();
                heard = '';
                turnSubmitted = true;
                showCaption('');
                submit(text);
                return;
            }
            if (!heard.trim()) emptyRuns += 1;
            if (emptyRuns >= 4) {
                // Four sessions in a row heard nothing at all. Restarting again
                // would only blink the microphone at the user, so stop and say
                // what to do instead.
                handsFree = false;
                syncToggles();
                setState('error', 'mic se kuch nahi aa raha — mic permission check karo, ya neeche type karo');
                return;
            }
            if (handsFree && state === 'listening' && !document.hidden) {
                window.setTimeout(function () {
                    if (handsFree && state === 'listening' && !document.hidden) startListening();
                }, 400);
            }
        };
        recogniser = rec;
        try {
            rec.start();
            setState('listening', 'listening — speak');
        } catch (err) {
            recogniser = null;
            setState('error', 'could not start recognition: ' + (err.message || err));
        }
    }

    function stopListening() {
        if (recogniser) {
            try { recogniser.stop(); } catch (e) { /* already stopped */ }
            recogniser = null;
        }
        stopRecorder();
        releaseMic();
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
            if (quiet >= 1100) stopRecorder();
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
        startListening();
    }

    // The natural voices come from the server, so they are listed only when the
    // endpoint says they exist - never advertised from hope.
    function fillVoices() {
        if (!els.voice) return;
        var keep = els.voice.value && els.voice.value !== 'auto' ? els.voice.value : null;
        var remembered = null;
        try { remembered = window.localStorage.getItem('gluten-voice'); } catch (e) { /* private mode */ }
        els.voice.innerHTML = '';

        var natural = document.createElement('optgroup');
        natural.label = 'Natural (human)';
        var device = document.createElement('optgroup');
        device.label = 'This device';

        function add(group, value, text) {
            var opt = document.createElement('option');
            opt.value = value;
            opt.textContent = text;
            group.appendChild(opt);
            return opt;
        }

        var automatic = add(device, 'auto', 'Automatic (device)');
        (TTS ? window.speechSynthesis.getVoices() : []).forEach(function (v) {
            add(device, 'device:' + v.name, v.name + ' · ' + v.lang);
        });
        els.voice.appendChild(device);

        var chosen = null;
        fetch('/api/voice/voices').then(function (r) { return r.json(); }).then(function (data) {
            if (data && data.available && data.voices && data.voices.length) {
                data.voices.forEach(function (v) {
                    var opt = add(natural, 'neural:' + v.id, v.label);
                    if (v.id === data.default) chosen = opt.value;
                });
                els.voice.insertBefore(natural, device);
                setMeta('voice: natural (' + (data.default || '') + ')');
                if (!keep && !remembered && chosen) els.voice.value = chosen;
                reportCapabilities();
            } else {
                setMeta('voice: device only (natural voices unavailable)');
            }
        }).catch(function () { /* the device list is already usable */ });

        if (keep) els.voice.value = keep;
        else if (remembered) els.voice.value = remembered;
    }

    function rememberVoice() {
        try { window.localStorage.setItem('gluten-voice', els.voice.value || 'auto'); } catch (e) { /* ignore */ }
        neuralBroken = false;
    }

    function wire() {
        if (els.mic) els.mic.addEventListener('click', toggleTalk);
        // Always-available path: a microphone problem must never leave someone
        // with no way to ask a question.
        if (els.typeForm) els.typeForm.addEventListener('submit', function (e) {
            e.preventDefault();
            var text = ((els.typeInput && els.typeInput.value) || '').trim();
            if (!text) return;
            els.typeInput.value = '';
            stopListening();
            submit(text);
        });
        if (els.handsFree) els.handsFree.addEventListener('click', function () {
            handsFree = !handsFree;
            syncToggles();
            if (handsFree && state !== 'listening') {
                startListening();
            } else if (!handsFree && state === 'listening') {
                stopListening();
            }
        });
        // Hearing the voice is the only way to choose one. Without this the
        // picker was a list of names nobody could judge.
        if (els.preview) els.preview.addEventListener('click', function () {
            stopSpeaking();
            lastSpoken = 'Haan boliye, main GLUTEN hoon. Aap kya poochna chahte hain?';
            lastSpokenAt = Date.now();
            speak(lastSpoken);
        });
        if (els.voice) els.voice.addEventListener('change', function () {
            rememberVoice();
            if (els.preview) els.preview.click();
        });
        if (els.speed) {
            var savedRate = null;
            try { savedRate = window.localStorage.getItem('gluten-voice-rate'); } catch (e) { /* private mode */ }
            if (savedRate) els.speed.value = savedRate;
            els.speed.addEventListener('change', function () {
                try { window.localStorage.setItem('gluten-voice-rate', els.speed.value); } catch (e) { /* ignore */ }
                if (els.preview) els.preview.click();
            });
        }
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
            parts.push(chosenNeuralVoice().indexOf('gemini:') === 0
                ? 'expressive Gemini voice (server)'
                : (chosenNeuralVoice() ? 'natural Edge voice (server)' : (TTS ? 'device voice' : 'no voice output')));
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
        syncToggles();
        reportCapabilities();
        requestAnimationFrame(drawOrb);
        fillVoices();
    }

    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot);
    else boot();
})();
