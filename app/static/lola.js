/* Lola's laser cows: the small game on the /lola page.
   Lola shoots cows from her eyes; a balloon that is hit bursts into candy.
   After a round the score can go on the leaderboard under a name. */
(function () {
    'use strict';

    var ROUND_SECONDS = 45;
    var MAX_BALLOONS = 14;
    var MAX_BITS = 260;
    var COOLDOWN = 0.14; // seconds between two shots
    var FLASH = 0.18; // how long the eyes glow after a shot
    var COLORS = ['#f472b6', '#60a5fa', '#fb923c', '#a78bfa', '#34d399', '#f87171', '#38bdf8'];
    var GOLD = '#fbbf24';
    var CANDY = ['\uD83C\uDF6C', '\uD83C\uDF6D', '\uD83C\uDF6B', '\uD83C\uDF69', '\uD83E\uDDC1', '\uD83C\uDF6A'];
    var COW = '\uD83D\uDC04';
    var SPARKLE = '\u2728';
    var MEDALS = ['\uD83E\uDD47', '\uD83E\uDD48', '\uD83E\uDD49']; // first, second and third place
    // Where Lola's eyes are in her drawing (viewBox 300 x 360)
    var EYES = [[118, 150], [182, 150]];

    // How far the point (px, py) is from the line piece (ax, ay)-(bx, by)
    function distanceToSegment(px, py, ax, ay, bx, by) {
        var dx = bx - ax, dy = by - ay;
        var length = dx * dx + dy * dy;
        var t = length ? ((px - ax) * dx + (py - ay) * dy) / length : 0;
        t = Math.max(0, Math.min(1, t));
        var x = ax + t * dx - px, y = ay + t * dy - py;
        return Math.sqrt(x * x + y * y);
    }

    // ---------- The game itself: no page and no drawing in here ----------
    function createGame(options) {
        options = options || {};
        var random = options.random || Math.random;
        var game = {
            width: options.width || 360,
            height: options.height || 480,
            duration: options.duration || ROUND_SECONDS,
            calm: !!options.calm, // fewer flying bits, for "reduce motion"
            running: false,
            over: false,
            timeLeft: 0,
            elapsed: 0,
            score: 0,
            popped: 0,
            missed: 0,
            balloons: [],
            cows: [],
            bits: [],
            spawnIn: 0,
            cooldown: 0,
            flash: 0
        };

        function between(low, high) { return low + (high - low) * random(); }
        function pick(list) { return list[Math.min(Math.floor(random() * list.length), list.length - 1)]; }
        function size() { return Math.min(Math.max(game.width / 420, 0.8), 1.25); }

        function addBit(bit) {
            game.bits.push(bit);
            if (game.bits.length > MAX_BITS) game.bits.splice(0, game.bits.length - MAX_BITS);
        }

        game.resize = function (width, height) {
            game.width = width;
            game.height = height;
        };

        game.start = function () {
            game.running = true;
            game.over = false;
            game.timeLeft = game.duration;
            game.elapsed = 0;
            game.score = 0;
            game.popped = 0;
            game.missed = 0;
            game.balloons = [];
            game.cows = [];
            game.bits = [];
            game.spawnIn = 0.2;
            game.cooldown = 0;
            game.flash = 0;
        };

        // A new balloon just under the bottom edge. Small ones are faster and
        // worth 3, gold ones are the fastest and worth 5.
        game.addBalloon = function (kind) {
            var s = size();
            if (!kind) {
                var roll = random();
                kind = roll < 0.07 && game.elapsed > 5 ? 'gold' : roll < 0.25 ? 'small' : 'normal';
            }
            var radius = (kind === 'normal' ? between(26, 34) : kind === 'small' ? 18 : 22) * s;
            var speed = kind === 'normal' ? between(70, 105) : kind === 'small' ? between(115, 150) : between(150, 185);
            var sway = between(6, 22) * s;
            var room = Math.max(game.width - 2 * (radius + sway), 1);
            var balloon = {
                kind: kind,
                points: kind === 'normal' ? 1 : kind === 'small' ? 3 : 5,
                color: kind === 'gold' ? GOLD : pick(COLORS),
                r: radius,
                baseX: radius + sway + random() * room,
                x: 0,
                y: game.height + radius + 10,
                // Faster as the round goes on, and on a taller field
                speed: speed * (1 + 0.7 * game.elapsed / game.duration) * (game.height / 480),
                sway: between(0, 6.28),
                swayAmp: sway,
                swaySpeed: between(1, 2.2)
            };
            balloon.x = balloon.baseX + Math.sin(balloon.sway) * balloon.swayAmp;
            game.balloons.push(balloon);
            return balloon;
        };

        // Candy fireworks where a balloon was
        function burst(balloon, scored) {
            var s = size();
            var count = (balloon.kind === 'gold' ? 18 : 12) / (game.calm ? 2 : 1);
            var i, angle, speed;
            if (!game.calm) {
                addBit({ kind: 'ring', x: balloon.x, y: balloon.y, r: balloon.r * 0.6, grow: 220 * s, color: balloon.color, life: 0.35, max: 0.35 });
            }
            for (i = 0; i < count; i += 1) {
                angle = (i / count) * 6.283 + between(-0.25, 0.25);
                speed = between(120, 320) * s;
                if (i % 5 < 3) {
                    addBit({
                        kind: 'candy', glyph: pick(CANDY), size: between(16, 26) * s,
                        x: balloon.x, y: balloon.y, vx: Math.cos(angle) * speed, vy: Math.sin(angle) * speed - 60 * s,
                        rot: between(0, 6.28), spin: between(-6, 6), life: between(0.9, 1.5), max: 1.5
                    });
                } else {
                    addBit({
                        kind: 'spark', color: i % 2 ? balloon.color : '#fff', size: between(2, 4) * s,
                        x: balloon.x, y: balloon.y, vx: Math.cos(angle) * speed * 1.3, vy: Math.sin(angle) * speed * 1.3,
                        life: between(0.5, 0.9), max: 0.9
                    });
                }
            }
            if (scored) {
                addBit({ kind: 'text', text: '+' + balloon.points, color: balloon.kind === 'gold' ? GOLD : '#fff', x: balloon.x, y: balloon.y, vy: -70 * s, life: 0.8, max: 0.8 });
            }
        }

        function pop(index, scored) {
            var balloon = game.balloons.splice(index, 1)[0];
            if (scored) {
                game.score += balloon.points;
                game.popped += 1;
            }
            burst(balloon, scored);
        }

        // Shoot at (x, y): one cow from each eye. `eyes` is a list of {x, y}.
        game.fire = function (x, y, eyes) {
            if (!game.running || game.cooldown > 0) return false;
            var speed = 900 * size();
            (eyes || []).forEach(function (eye) {
                var dx = x - eye.x, dy = y - eye.y;
                var length = Math.sqrt(dx * dx + dy * dy);
                if (length < 1) { dx = 0; dy = -1; length = 1; }
                game.cows.push({ x: eye.x, y: eye.y, ox: eye.x, oy: eye.y, vx: dx / length * speed, vy: dy / length * speed });
            });
            game.cooldown = COOLDOWN;
            game.flash = FLASH;
            return true;
        };

        function finish() {
            game.running = false;
            game.over = true;
            game.timeLeft = 0;
            game.cows = [];
            // What is left goes up in candy, for the show: no points
            while (game.balloons.length) pop(game.balloons.length - 1, false);
        }

        game.step = function (dt) {
            var i, j, item, hit;
            if (!(dt > 0)) return;
            game.cooldown = Math.max(game.cooldown - dt, 0);
            game.flash = Math.max(game.flash - dt, 0);

            if (game.running) {
                game.elapsed += dt;
                game.timeLeft -= dt;
                game.spawnIn -= dt;
                if (game.spawnIn <= 0) {
                    if (game.balloons.length < MAX_BALLOONS) game.addBalloon();
                    // From one every 0.9 s down to one every 0.35 s
                    game.spawnIn = (0.9 - 0.55 * Math.min(game.elapsed / game.duration, 1)) * between(0.7, 1.3);
                }
                for (i = game.balloons.length - 1; i >= 0; i -= 1) {
                    item = game.balloons[i];
                    item.y -= item.speed * dt;
                    item.sway += item.swaySpeed * dt;
                    item.x = item.baseX + Math.sin(item.sway) * item.swayAmp;
                    if (item.y < -item.r - 40) {
                        game.balloons.splice(i, 1);
                        game.missed += 1;
                    }
                }
            }

            for (i = game.cows.length - 1; i >= 0; i -= 1) {
                item = game.cows[i];
                var fromX = item.x, fromY = item.y;
                item.x += item.vx * dt;
                item.y += item.vy * dt;
                hit = -1;
                // Along the whole path of this step, so a fast cow cannot skip a balloon
                for (j = 0; j < game.balloons.length; j += 1) {
                    if (distanceToSegment(game.balloons[j].x, game.balloons[j].y, fromX, fromY, item.x, item.y) < game.balloons[j].r + 9) {
                        hit = j;
                        break;
                    }
                }
                if (hit >= 0) {
                    pop(hit, true);
                    game.cows.splice(i, 1);
                } else if (item.x < -60 || item.x > game.width + 60 || item.y < -60 || item.y > game.height + 60) {
                    game.cows.splice(i, 1);
                }
            }

            for (i = game.bits.length - 1; i >= 0; i -= 1) {
                item = game.bits[i];
                item.life -= dt;
                if (item.life <= 0) {
                    game.bits.splice(i, 1);
                } else if (item.kind === 'ring') {
                    item.r += item.grow * dt;
                } else if (item.kind === 'text') {
                    item.y += item.vy * dt;
                } else {
                    item.vy += 420 * dt;
                    item.x += item.vx * dt;
                    item.y += item.vy * dt;
                    if (item.kind === 'candy') item.rot += item.spin * dt;
                }
            }

            if (game.running && game.timeLeft <= 0) finish();
        };

        return game;
    }

    // ---------- The page: drawing, taps and the leaderboard ----------
    function boot(win, doc) {
        var stage = doc.getElementById('lola-stage');
        var canvas = doc.getElementById('lola-canvas');
        var panel = doc.getElementById('lola-panel');
        var message = doc.getElementById('lola-message');
        var button = doc.getElementById('lola-start');
        if (!stage || !canvas || !panel || !message || !button || !canvas.getContext) return null;
        var ctx = canvas.getContext('2d');
        if (!ctx) return null;

        var lola = doc.getElementById('lola-svg');
        var scoreText = doc.getElementById('lola-score');
        var timeText = doc.getElementById('lola-time');
        var bestText = doc.getElementById('lola-best');
        // Saving a score: all of it is optional, the game plays without
        var saveForm = doc.getElementById('lola-save');
        var nameInput = doc.getElementById('lola-name');
        var saveButton = doc.getElementById('lola-save-button');
        var saveStatus = doc.getElementById('lola-save-status');
        var boardList = doc.getElementById('lola-board-list');
        var boardEmpty = doc.getElementById('lola-board-empty');
        var scoreUrl = stage.getAttribute ? stage.getAttribute('data-score-url') : null;
        var formToken = stage.getAttribute ? stage.getAttribute('data-csrf') : null;
        var canSave = !!(saveForm && nameInput && saveButton && scoreUrl && win.fetch);
        var result = null; // the round that can still be saved: { score, popped }
        var saving = null; // the round that is on its way to the server
        var myName = '';
        var calm = !!(win.matchMedia && win.matchMedia('(prefers-reduced-motion: reduce)').matches);
        var game = createGame({ calm: calm });
        var frameId = 0, last = null, endShown = true, shown = {};
        var sprites = {};
        var best = 0;

        try { best = parseInt(win.localStorage.getItem('lola-best'), 10) || 0; } catch (error) { best = 0; }
        try { myName = String(win.localStorage.getItem('lola-name') || ''); } catch (error) { myName = ''; }

        function setText(element, key, value) {
            if (element && shown[key] !== value) {
                shown[key] = value;
                element.textContent = String(value);
            }
        }

        function hud() {
            setText(scoreText, 'score', game.score);
            setText(timeText, 'time', Math.max(Math.ceil(game.timeLeft), 0));
            setText(bestText, 'best', best);
        }

        // An emoji drawn once on its own small canvas: much faster than text every frame
        function sprite(glyph) {
            if (!sprites[glyph]) {
                var picture = doc.createElement('canvas');
                picture.width = 72;
                picture.height = 72;
                var pen = picture.getContext('2d');
                pen.font = '54px "Apple Color Emoji", "Segoe UI Emoji", "Noto Color Emoji", sans-serif';
                pen.textAlign = 'center';
                pen.textBaseline = 'middle';
                pen.fillText(glyph, 36, 39);
                sprites[glyph] = picture;
            }
            return sprites[glyph];
        }

        function resize() {
            var box = stage.getBoundingClientRect();
            var ratio = Math.min(win.devicePixelRatio || 1, 2);
            if (!box.width || !box.height) return;
            canvas.width = Math.round(box.width * ratio);
            canvas.height = Math.round(box.height * ratio);
            ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
            game.resize(box.width, box.height);
        }

        // Where Lola's eyes are on the canvas right now (she bobs up and down)
        function eyes() {
            if (!lola) return [{ x: game.width / 2 - 20, y: game.height - 80 }, { x: game.width / 2 + 20, y: game.height - 80 }];
            var field = canvas.getBoundingClientRect();
            var box = lola.getBoundingClientRect();
            return EYES.map(function (eye) {
                return { x: box.left - field.left + box.width * eye[0] / 300, y: box.top - field.top + box.height * eye[1] / 360 };
            });
        }

        function drawBalloon(balloon) {
            var rx = balloon.r * 0.84, ry = balloon.r;
            // string
            ctx.strokeStyle = 'rgba(255, 255, 255, 0.45)';
            ctx.lineWidth = 1.2;
            ctx.beginPath();
            ctx.moveTo(balloon.x, balloon.y + ry + 5);
            ctx.quadraticCurveTo(balloon.x + Math.sin(balloon.sway * 2) * 8, balloon.y + ry + balloon.r * 0.9, balloon.x, balloon.y + ry + balloon.r * 1.7);
            ctx.stroke();
            // knot
            ctx.fillStyle = balloon.color;
            ctx.beginPath();
            ctx.moveTo(balloon.x, balloon.y + ry - 2);
            ctx.lineTo(balloon.x - 5, balloon.y + ry + 7);
            ctx.lineTo(balloon.x + 5, balloon.y + ry + 7);
            ctx.closePath();
            ctx.fill();
            // body, with a shine
            ctx.beginPath();
            ctx.ellipse(balloon.x, balloon.y, rx, ry, 0, 0, 6.2832);
            ctx.fill();
            ctx.fillStyle = 'rgba(255, 255, 255, 0.38)';
            ctx.beginPath();
            ctx.ellipse(balloon.x - rx * 0.36, balloon.y - ry * 0.38, rx * 0.22, ry * 0.34, -0.5, 0, 6.2832);
            ctx.fill();
            if (balloon.kind === 'gold') {
                ctx.drawImage(sprite(SPARKLE), balloon.x + rx * 0.2, balloon.y - ry * 1.25, balloon.r, balloon.r);
            }
        }

        function drawCow(cow, s) {
            var speed = Math.sqrt(cow.vx * cow.vx + cow.vy * cow.vy) || 1;
            var dx = cow.vx / speed, dy = cow.vy / speed;
            var gone = Math.sqrt((cow.x - cow.ox) * (cow.x - cow.ox) + (cow.y - cow.oy) * (cow.y - cow.oy));
            var tail = Math.min(130 * s, gone);
            var tailX = cow.x - dx * tail, tailY = cow.y - dy * tail;
            // the laser behind the cow
            if (tail > 1) {
                var beam = ctx.createLinearGradient(tailX, tailY, cow.x, cow.y);
                beam.addColorStop(0, 'rgba(163, 255, 92, 0)');
                beam.addColorStop(1, 'rgba(163, 255, 92, 0.95)');
                ctx.lineCap = 'round';
                ctx.strokeStyle = beam;
                ctx.lineWidth = 5 * s;
                ctx.beginPath();
                ctx.moveTo(tailX, tailY);
                ctx.lineTo(cow.x, cow.y);
                ctx.stroke();
                ctx.strokeStyle = 'rgba(255, 255, 255, 0.8)';
                ctx.lineWidth = 1.5 * s;
                ctx.beginPath();
                ctx.moveTo(cow.x - dx * tail * 0.5, cow.y - dy * tail * 0.5);
                ctx.lineTo(cow.x, cow.y);
                ctx.stroke();
            }
            // the cow, head first (the emoji looks to the left)
            var side = 26 * s;
            ctx.save();
            ctx.translate(cow.x, cow.y);
            ctx.rotate(Math.atan2(dy, dx) + Math.PI);
            if (dx > 0) ctx.scale(1, -1);
            ctx.drawImage(sprite(COW), -side / 2, -side / 2, side, side);
            ctx.restore();
        }

        function drawBit(bit) {
            var fade = Math.max(Math.min(bit.life / (bit.max * 0.5), 1), 0);
            ctx.globalAlpha = fade;
            if (bit.kind === 'candy') {
                ctx.save();
                ctx.translate(bit.x, bit.y);
                ctx.rotate(bit.rot);
                ctx.drawImage(sprite(bit.glyph), -bit.size / 2, -bit.size / 2, bit.size, bit.size);
                ctx.restore();
            } else if (bit.kind === 'spark') {
                ctx.fillStyle = bit.color;
                ctx.beginPath();
                ctx.arc(bit.x, bit.y, bit.size, 0, 6.2832);
                ctx.fill();
            } else if (bit.kind === 'ring') {
                ctx.strokeStyle = bit.color;
                ctx.lineWidth = 3;
                ctx.beginPath();
                ctx.arc(bit.x, bit.y, bit.r, 0, 6.2832);
                ctx.stroke();
            } else {
                ctx.fillStyle = bit.color;
                ctx.font = '800 20px system-ui, -apple-system, "Segoe UI", Roboto, sans-serif';
                ctx.textAlign = 'center';
                ctx.textBaseline = 'middle';
                ctx.fillText(bit.text, bit.x, bit.y);
            }
            ctx.globalAlpha = 1;
        }

        function draw() {
            var s = Math.min(Math.max(game.width / 420, 0.8), 1.25);
            ctx.clearRect(0, 0, game.width, game.height);
            if (game.flash > 0) {
                // her eyes light up when she shoots
                eyes().forEach(function (eye) {
                    var glow = ctx.createRadialGradient(eye.x, eye.y, 0, eye.x, eye.y, 30 * s);
                    glow.addColorStop(0, 'rgba(200, 255, 150, ' + (0.9 * game.flash / FLASH).toFixed(3) + ')');
                    glow.addColorStop(1, 'rgba(163, 255, 92, 0)');
                    ctx.fillStyle = glow;
                    ctx.beginPath();
                    ctx.arc(eye.x, eye.y, 30 * s, 0, 6.2832);
                    ctx.fill();
                });
            }
            game.balloons.forEach(drawBalloon);
            game.cows.forEach(function (cow) { drawCow(cow, s); });
            game.bits.forEach(drawBit);
        }

        // ----- The leaderboard -----
        function sameName(one, other) {
            return String(one).toLowerCase() === String(other).toLowerCase();
        }

        function say(text, wrong) {
            if (!saveStatus) return;
            saveStatus.textContent = text;
            saveStatus.className = 'save-status' + (wrong ? ' error' : '');
        }

        // The list as the server sent it: [{ rank, name, score }]
        function showBoard(rows) {
            if (!boardList) return;
            while (boardList.firstChild) boardList.removeChild(boardList.firstChild);
            rows.forEach(function (row) {
                var item = doc.createElement('li');
                if (myName && sameName(row.name, myName)) item.className = 'me';
                [['rank', row.rank <= 3 ? MEDALS[row.rank - 1] : row.rank], ['who', row.name], ['pts', row.score]].forEach(function (part) {
                    var span = doc.createElement('span');
                    span.className = part[0];
                    span.textContent = String(part[1]);
                    item.appendChild(span);
                });
                boardList.appendChild(item);
            });
            if (boardEmpty) boardEmpty.hidden = rows.length > 0;
        }

        // The list that came with the page: light up the name used on this phone
        function markMine() {
            if (!boardList || !myName || !boardList.querySelectorAll) return;
            Array.prototype.forEach.call(boardList.querySelectorAll('li'), function (item) {
                var who = item.querySelector('.who');
                if (who && sameName(who.textContent, myName)) item.className = 'me';
            });
        }

        function saved(round, name, data) {
            myName = data.name || name;
            try { win.localStorage.setItem('lola-name', myName); } catch (error) { /* private mode: not kept */ }
            var rows = data.top || [];
            showBoard(rows);
            if (result !== round) return; // the next round has started meanwhile
            result = null;
            saveForm.hidden = true;
            nameInput.value = myName;
            var shown = rows.some(function (row) { return row.rank === data.rank; });
            if (!data.rank) {
                say('This score did not reach the leaderboard.');
            } else if (!data.improved) {
                say('"' + myName + '" already has a better score: ' + data.best + ' (number ' + data.rank + ').');
            } else if (shown) {
                say('Saved! You are number ' + data.rank + ' on the leaderboard.');
            } else {
                say('Saved! You are number ' + data.rank + '; the list shows the top ' + rows.length + '.');
            }
            if (button.focus) button.focus();
        }

        function save(event) {
            if (event && event.preventDefault) event.preventDefault();
            if (!canSave || !result || saving === result) return;
            var round = result;
            var name = String(nameInput.value || '').replace(/\s+/g, ' ').trim();
            if (!name) {
                say('Fill in a name first.', true);
                if (nameInput.focus) nameInput.focus();
                return;
            }
            saving = round;
            saveButton.disabled = true;
            say('Saving\u2026');
            win.fetch(scoreUrl, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json', 'X-CSRFToken': formToken || '' },
                body: JSON.stringify({ name: name, score: round.score, popped: round.popped })
            }).then(function (response) {
                return response.json().catch(function () { return {}; }).then(function (data) {
                    return { ok: response.ok, data: data || {} };
                });
            }).catch(function () {
                return { ok: false, data: {} };
            }).then(function (answer) {
                if (saving === round) saving = null;
                if (answer.ok && answer.data.ok) {
                    saved(round, name, answer.data);
                } else if (result === round) {
                    saveButton.disabled = false;
                    say(answer.data.error || 'The score could not be saved. Try again.', true);
                }
            });
        }

        function showEnd() {
            endShown = true;
            var record = game.score > best;
            if (record) {
                best = game.score;
                try { win.localStorage.setItem('lola-best', String(best)); } catch (error) { /* private mode: not kept */ }
            }
            message.textContent = "Time's up! Score " + game.score + ' with ' + game.popped + ' balloon' + (game.popped === 1 ? '' : 's') +
                ' popped.' + (record ? ' New best!' : '');
            button.textContent = 'Play again';
            // A round with points can go on the leaderboard
            result = canSave && game.score > 0 ? { score: game.score, popped: game.popped } : null;
            say('');
            if (canSave) {
                saveForm.hidden = !result;
                saveButton.disabled = false;
                if (!nameInput.value) nameInput.value = myName;
            }
            stage.classList.remove('playing');
            panel.hidden = false;
            // Not at once: somebody who is still tapping would start a new round by accident
            button.disabled = true;
            win.setTimeout(function () {
                button.disabled = false;
                // With a score to save the name comes first (and a phone opens its keyboard on focus)
                if (!result && button.focus) button.focus();
            }, 900);
            hud();
        }

        function frame(now) {
            frameId = 0;
            var dt = last === null ? 0 : Math.min(Math.max((now - last) / 1000, 0), 0.05);
            last = now;
            game.step(dt);
            draw();
            hud();
            if (game.over && !endShown) showEnd();
            if (game.running || game.bits.length || game.cows.length) {
                frameId = win.requestAnimationFrame(frame);
            } else {
                last = null;
            }
        }

        function wake() {
            if (!frameId) {
                last = null;
                frameId = win.requestAnimationFrame(frame);
            }
        }

        function start() {
            if (button.disabled) return;
            resize();
            game.start();
            result = null;
            if (saveForm) saveForm.hidden = true;
            say('');
            endShown = false;
            panel.hidden = true;
            stage.classList.add('playing');
            hud();
            wake();
        }

        function shootAt(clientX, clientY) {
            var field = canvas.getBoundingClientRect();
            game.fire(clientX - field.left, clientY - field.top, eyes());
        }

        button.addEventListener('click', start);
        canvas.addEventListener('pointerdown', function (event) {
            if (!game.running) return;
            if (event.preventDefault) event.preventDefault();
            shootAt(event.clientX, event.clientY);
        });
        // No shooting from the keyboard: every shot has to be aimed
        if (canSave) saveForm.addEventListener('submit', save);
        win.addEventListener('resize', resize);
        // Back from another tab: no jump in time
        doc.addEventListener('visibilitychange', function () { last = null; });

        resize();
        hud();
        if (nameInput) nameInput.value = myName;
        markMine();
        // The score line and the explanation are only there when the game is
        ['lola-hud', 'lola-hint'].forEach(function (id) {
            var element = doc.getElementById(id);
            if (element) element.hidden = false;
        });
        panel.hidden = false;
        return game;
    }

    var game = typeof document !== 'undefined' ? boot(window, document) : null;
    // For the automated checks only: they ask for it before the script runs.
    // On the page itself the running game is not reachable from outside.
    if (typeof window !== 'undefined' && window.lolaTest) {
        window.lolaGameTest = { createGame: createGame, distanceToSegment: distanceToSegment, game: game };
    }
}());
