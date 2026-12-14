/* Progressive WebGL planetary network for the Control Room.
   Schematic only: geometry is deliberately not presented as live telemetry.
   Falls back to a static 2D schematic when WebGL is unavailable. */
(function () {
    'use strict';

    var canvases = Array.prototype.slice.call(document.querySelectorAll('canvas[data-holo-core]'));
    if (!canvases.length) return;

    var reduced = !!(window.matchMedia &&
        window.matchMedia('(prefers-reduced-motion: reduce)').matches);
    var raf = null;
    var visible = true;
    var disposed = false;
    var scenes = [];\n    var fallbackCanvases = [];

    function fallback(canvas) {
        var ctx = canvas.getContext('2d');
        if (!ctx) {
            canvas.setAttribute('data-holo-state', 'unavailable');
            return;
        }
        var dpr = Math.min(window.devicePixelRatio || 1, 1.5);
        var w = canvas.clientWidth || 320;
        var h = canvas.clientHeight || 220;
        canvas.width = Math.round(w * dpr);
        canvas.height = Math.round(h * dpr);
        ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
        ctx.clearRect(0, 0, w, h);
        var cx = w / 2, cy = h / 2, r = Math.min(w, h) * 0.34;
        [1, 0.76, 0.52].forEach(function (scale, i) {
            ctx.beginPath();
            ctx.arc(cx, cy, r * scale, 0, Math.PI * 2);
            ctx.strokeStyle = 'rgba(120,190,255,' + (0.12 + i * 0.05) + ')';
            ctx.lineWidth = 1;
            ctx.stroke();
        });
        for (var i = 0; i < 16; i++) {
            var a = i * Math.PI * 2 / 16;
            var x = cx + Math.cos(a) * r;
            var y = cy + Math.sin(a) * r;
            ctx.beginPath();
            ctx.moveTo(cx, cy);
            ctx.lineTo(x, y);
            ctx.strokeStyle = 'rgba(53,224,200,.13)';
            ctx.stroke();
            ctx.beginPath();
            ctx.arc(x, y, 2, 0, Math.PI * 2);
            ctx.fillStyle = i % 4 === 0 ? '#ffe165' : '#35e0c8';
            ctx.fill();
        }
        var glow = ctx.createRadialGradient(cx, cy, 1, cx, cy, r * 0.4);
        glow.addColorStop(0, 'rgba(168,85,247,.48)');
        glow.addColorStop(1, 'rgba(168,85,247,0)');
        ctx.fillStyle = glow;
        ctx.beginPath();
        ctx.arc(cx, cy, r * 0.4, 0, Math.PI * 2);
        ctx.fill();
        canvas.setAttribute('data-holo-state', '2d-fallback');\n        if (fallbackCanvases.indexOf(canvas) === -1) fallbackCanvases.push(canvas);
    }

    function shader(gl, type, source) {
        var item = gl.createShader(type);
        gl.shaderSource(item, source);
        gl.compileShader(item);
        if (!gl.getShaderParameter(item, gl.COMPILE_STATUS)) {
            var message = gl.getShaderInfoLog(item) || 'shader compilation failed';
            gl.deleteShader(item);
            throw new Error(message);
        }
        return item;
    }

    function makeGeometry() {
        var lines = [];
        var points = [];
        var lat, lon, a, b, steps = 48;
        function xyz(phi, theta, radius) {
            return [
                radius * Math.cos(phi) * Math.cos(theta),
                radius * Math.sin(phi),
                radius * Math.cos(phi) * Math.sin(theta)
            ];
        }
        function pair(out, p, q) {
            out.push(p[0], p[1], p[2], q[0], q[1], q[2]);
        }

        /* Latitude and longitude arcs form a rotating planetary wireframe. */
        for (lat = -7; lat <= 7; lat++) {
            var phi = lat * Math.PI / 16;
            for (lon = 0; lon < steps; lon++) {
                a = xyz(phi, lon * Math.PI * 2 / steps, 1);
                b = xyz(phi, (lon + 1) * Math.PI * 2 / steps, 1);
                pair(lines, a, b);
            }
        }
        for (lon = 0; lon < 16; lon++) {
            var theta = lon * Math.PI * 2 / 16;
            for (lat = 0; lat < 32; lat++) {
                a = xyz(-Math.PI / 2 + lat * Math.PI / 32, theta, 1);
                b = xyz(-Math.PI / 2 + (lat + 1) * Math.PI / 32, theta, 1);
                pair(lines, a, b);
            }
        }

        /* Three orbital tracks and small network relays. */
        for (var ring = 0; ring < 3; ring++) {
            var tilt = ring * 0.62 - 0.62;
            var radius = 1.22 + ring * 0.11;
            for (lon = 0; lon < steps; lon++) {
                var t1 = lon * Math.PI * 2 / steps;
                var t2 = (lon + 1) * Math.PI * 2 / steps;
                a = [Math.cos(t1) * radius, Math.sin(t1) * Math.sin(tilt) * radius,
                    Math.sin(t1) * Math.cos(tilt) * radius];
                b = [Math.cos(t2) * radius, Math.sin(t2) * Math.sin(tilt) * radius,
                    Math.sin(t2) * Math.cos(tilt) * radius];
                pair(lines, a, b);
            }
        }
        for (var n = 0; n < 18; n++) {
            var p = xyz(-1.25 + (n % 9) * 0.31, n * 2.399963, 1.025);
            points.push(p[0], p[1], p[2]);
        }
        return { lines: new Float32Array(lines), points: new Float32Array(points) };
    }

    function createScene(canvas) {
        var gl = canvas.getContext('webgl', {
            alpha: true, antialias: true, depth: true, powerPreference: 'low-power'
        }) || canvas.getContext('experimental-webgl');
        if (!gl) {
            fallback(canvas);
            return null;
        }

        try {
            var vertex = [
                'attribute vec3 aPosition;',
                'uniform float uAngle;',
                'uniform float uAspect;',
                'uniform float uPointSize;',
                'void main() {',
                '  float c = cos(uAngle); float s = sin(uAngle);',
                '  vec3 p = vec3(c*aPosition.x + s*aPosition.z, aPosition.y, -s*aPosition.x + c*aPosition.z);',
                '  float cx = cos(-0.34); float sx = sin(-0.34);',
                '  p = vec3(p.x, cx*p.y - sx*p.z, sx*p.y + cx*p.z);',
                '  float depth = 3.35 + p.z;',
                '  gl_Position = vec4(p.x / (depth * uAspect), p.y / depth, p.z / 5.0, 1.0);',
                '  gl_PointSize = uPointSize * (2.8 / depth);',
                '}'
            ].join('\n');
            var fragment = [
                'precision mediump float;',
                'uniform vec4 uColor;',
                'void main() {',
                '  gl_FragColor = uColor;',
                '}'
            ].join('\n');
            var program = gl.createProgram();
            gl.attachShader(program, shader(gl, gl.VERTEX_SHADER, vertex));
            gl.attachShader(program, shader(gl, gl.FRAGMENT_SHADER, fragment));
            gl.linkProgram(program);
            if (!gl.getProgramParameter(program, gl.LINK_STATUS)) {
                throw new Error(gl.getProgramInfoLog(program) || 'program link failed');
            }

            var geometry = makeGeometry();
            function buffer(data) {
                var item = gl.createBuffer();
                gl.bindBuffer(gl.ARRAY_BUFFER, item);
                gl.bufferData(gl.ARRAY_BUFFER, data, gl.STATIC_DRAW);
                return item;
            }
            var lineBuffer = buffer(geometry.lines);
            var pointBuffer = buffer(geometry.points);
            var position = gl.getAttribLocation(program, 'aPosition');
            var angle = gl.getUniformLocation(program, 'uAngle');
            var aspect = gl.getUniformLocation(program, 'uAspect');
            var pointSize = gl.getUniformLocation(program, 'uPointSize');
            var color = gl.getUniformLocation(program, 'uColor');
            var lineCount = geometry.lines.length / 3;
            var pointCount = geometry.points.length / 3;
            var start = performance.now();

            function resize() {
                var dpr = Math.min(window.devicePixelRatio || 1, 1.5);
                var w = Math.max(1, canvas.clientWidth || 320);
                var h = Math.max(1, canvas.clientHeight || 220);
                var width = Math.round(w * dpr);
                var height = Math.round(h * dpr);
                if (canvas.width !== width || canvas.height !== height) {
                    canvas.width = width;
                    canvas.height = height;
                }
                gl.viewport(0, 0, width, height);
            }

            function draw(now) {
                if (disposed || !visible || document.hidden) return;
                resize();
                gl.clearColor(0, 0, 0, 0);
                gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
                gl.enable(gl.BLEND);
                gl.blendFunc(gl.SRC_ALPHA, gl.ONE);
                gl.enable(gl.DEPTH_TEST);
                gl.useProgram(program);
                gl.uniform1f(angle, reduced ? 0.45 : (now - start) * 0.00016);
                gl.uniform1f(aspect, Math.max(0.7, (canvas.clientWidth || 320) / (canvas.clientHeight || 220)));
                gl.uniform1f(pointSize, 5.2);
                gl.bindBuffer(gl.ARRAY_BUFFER, lineBuffer);
                gl.enableVertexAttribArray(position);
                gl.vertexAttribPointer(position, 3, gl.FLOAT, false, 0, 0);
                gl.uniform4f(color, 0.20, 0.78, 0.88, 0.48);
                gl.drawArrays(gl.LINES, 0, lineCount);
                gl.bindBuffer(gl.ARRAY_BUFFER, pointBuffer);
                gl.vertexAttribPointer(position, 3, gl.FLOAT, false, 0, 0);
                gl.uniform4f(color, 1.0, 0.88, 0.40, 0.95);
                gl.drawArrays(gl.POINTS, 0, pointCount);
            }

            canvas.addEventListener('webglcontextlost', function (event) {
                event.preventDefault();
                if (raf !== null) window.cancelAnimationFrame(raf);
                raf = null;
                canvas.setAttribute('data-holo-state', 'context-lost');
            }, false);
            canvas.setAttribute('data-holo-state', 'webgl');
            return { draw: draw, resize: resize };
        } catch (error) {
            canvas.setAttribute('data-holo-state', 'unavailable');
            return null;
        }
    }

    canvases.forEach(function (canvas) {
        var scene = createScene(canvas);
        if (scene) scenes.push(scene);
    });

    function start() {
        if (disposed || document.hidden || !visible || reduced) {
            if (reduced) scenes.forEach(function (scene) { scene.draw(performance.now()); });
            return;
        }
        if (raf === null && scenes.length) {
            var tick = function (now) {
                raf = null;
                if (disposed || document.hidden || !visible) return;
                scenes.forEach(function (scene) { scene.draw(now); });
                if (!reduced) raf = window.requestAnimationFrame(tick);
            };
            raf = window.requestAnimationFrame(tick);
        }
    }

    function stop() {
        if (raf !== null) window.cancelAnimationFrame(raf);
        raf = null;
    }

    window.addEventListener('resize', function () {
        scenes.forEach(function (scene) { scene.resize(); });
        start();
    }, { passive: true });
    document.addEventListener('visibilitychange', function () {
        if (document.hidden) stop();
        else start();
    });
    if ('IntersectionObserver' in window) {
        var observer = new IntersectionObserver(function (entries) {
            visible = entries.some(function (entry) { return entry.isIntersecting; });
            if (visible) start();
            else stop();
        }, { threshold: 0.05 });
        canvases.forEach(function (canvas) { observer.observe(canvas); });
    }
    start();
    document.documentElement.dataset.holoCore = scenes.length ? 'webgl' : 'fallback';
})();