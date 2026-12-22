/* Player pages of the KvK planner: step-by-step sign-up form, time zone
   switch, closing-time countdown, schedule tabs. No libraries needed. */
(function () {
    'use strict';

    var doc = document;

    function $(selector, scope) {
        return (scope || doc).querySelector(selector);
    }

    function $all(selector, scope) {
        return Array.prototype.slice.call((scope || doc).querySelectorAll(selector));
    }

    function pad(number) {
        return (number < 10 ? '0' : '') + number;
    }

    function make(tag, className, content) {
        var node = doc.createElement(tag);
        if (className) node.className = className;
        if (content !== undefined && content !== null) node.textContent = content;
        return node;
    }

    function empty(node) {
        while (node.firstChild) node.removeChild(node.firstChild);
    }

    // Digits typed on an Arabic, Persian or full-width (Chinese, Japanese,
    // Korean) keyboard as plain 0-9, like the server does (western_digits)
    function westernDigits(value) {
        return String(value).replace(/[\u0660-\u0669\u06F0-\u06F9\uFF10-\uFF19]/g, function (digit) {
            var code = digit.charCodeAt(0);
            return String(code - (code >= 0xFF10 ? 0xFF10 : code >= 0x06F0 ? 0x06F0 : 0x0660));
        });
    }

    function capitalize(message) {
        if (!message) return '';
        var first = message.charAt(0);
        try {
            // In the page's language: Turkish "i" becomes "İ", not "I"
            first = first.toLocaleUpperCase(doc.documentElement.getAttribute('lang') || undefined);
        } catch (error) {
            first = first.toUpperCase();
        }
        return first + message.slice(1);
    }

    // Translated texts, handed over by the page
    var I18N = {};
    try {
        I18N = JSON.parse($('#i18n').textContent) || {};
    } catch (error) {
        I18N = {};
    }

    function text(key, values) {
        var result = I18N[key] || '';
        if (values) {
            Object.keys(values).forEach(function (name) {
                result = result.split('{' + name + '}').join(String(values[name]));
            });
        }
        return result;
    }

    // ------------------------------------------------------------------
    // Times: every time on the page is an element <span class="t"
    // data-start data-end> in minutes after 00:00 UTC. The switch shows them
    // in UTC or in the visitor's own time zone.
    // ------------------------------------------------------------------

    var TZ_KEY = 'kvk-time';
    var localOffset = -new Date().getTimezoneOffset(); // minutes ahead of UTC
    var tzMode = 'utc';
    try {
        if (window.localStorage.getItem(TZ_KEY) === 'local' && localOffset !== 0) tzMode = 'local';
    } catch (error) {
        tzMode = 'utc';
    }

    function clock(minutes) {
        var inDay = ((minutes % 1440) + 1440) % 1440;
        return pad(Math.floor(inDay / 60)) + ':' + pad(inDay % 60);
    }

    function offsetName() {
        var size = Math.abs(localOffset);
        return 'UTC' + (localOffset < 0 ? '\u2212' : '+') + Math.floor(size / 60) + (size % 60 ? ':' + pad(size % 60) : '');
    }

    function relabel(scope) {
        var shift = tzMode === 'local' ? localOffset : 0;
        $all('.t', scope).forEach(function (node) {
            var start = Number(node.getAttribute('data-start'));
            var end = Number(node.getAttribute('data-end'));
            if (isNaN(start) || isNaN(end)) return;
            node.textContent = clock(start + shift) + '\u2013' + clock(end + shift);
            // Mark a time that falls on the next or previous day in the visitor's zone
            var dayShift = shift ? Math.floor((start + shift) / 1440) : 0;
            if (dayShift > 0) node.setAttribute('data-shift', '+1');
            else if (dayShift < 0) node.setAttribute('data-shift', '\u22121');
            else node.removeAttribute('data-shift');
        });
    }

    function showTzState() {
        $all('[data-tz]').forEach(function (button) {
            button.setAttribute('aria-pressed', button.getAttribute('data-tz') === tzMode ? 'true' : 'false');
        });
        $all('.tz-note').forEach(function (note) {
            note.hidden = tzMode !== 'local';
        });
    }

    function setTz(mode) {
        tzMode = mode === 'local' ? 'local' : 'utc';
        try {
            window.localStorage.setItem(TZ_KEY, tzMode);
        } catch (error) { /* private mode: the choice just is not remembered */ }
        relabel();
        showTzState();
    }

    function initTimes() {
        if (localOffset === 0) {
            // The visitor's clock is on UTC: nothing to switch
            $all('.tz').forEach(function (box) { box.hidden = true; });
            return;
        }
        $all('.tz-local-label').forEach(function (label) {
            label.textContent = text('my_time') + ' (' + offsetName() + ')';
        });
        relabel();
        showTzState();
    }

    // ------------------------------------------------------------------
    // Closing time: shown in the visitor's own time, with a countdown
    // ------------------------------------------------------------------

    function initCountdown() {
        var banner = $('#closing-banner');
        if (!banner) return;
        var closes = new Date(banner.getAttribute('data-closes-at') + ':00Z');
        if (isNaN(closes.getTime())) return;
        var localLabel = $('#closing-local');
        var countdown = $('#closing-countdown');
        try {
            localLabel.textContent = '(' + text('your_time') + ': ' + closes.toLocaleString([], {
                weekday: 'short', day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit'
            }) + ')';
        } catch (error) {
            localLabel.textContent = '';
        }
        // Count down on the server's clock, so a wrong phone clock does not matter
        var serverNow = Number(banner.getAttribute('data-server-now'));
        var clockOffset = serverNow > 0 ? serverNow - Date.now() : 0;
        var timer = null;
        // A closing time per day: when one day closes the form stays open for
        // the other days, so a form somebody is filling in is not reloaded
        var perDay = banner.getAttribute('data-per-day') === '1';
        var touched = false;
        var signup = $('#signup');
        if (perDay && signup) {
            signup.addEventListener('input', function () { touched = true; });
            signup.addEventListener('change', function () { touched = true; });
        }

        function tick() {
            var seconds = Math.floor((closes.getTime() - (Date.now() + clockOffset)) / 1000);
            if (seconds <= 0) {
                countdown.textContent = text('countdown', { time: '0' + text('unit_m') });
                if (timer) clearInterval(timer);
                if (perDay && touched) return;
                // Reload once to show the "closed" page (never in a loop)
                var key = 'closing-reload-' + banner.getAttribute('data-closes-at');
                try {
                    if (!window.sessionStorage.getItem(key)) {
                        window.sessionStorage.setItem(key, '1');
                        window.location.reload();
                    }
                } catch (error) { /* no sessionStorage: stay on the page */ }
                return;
            }
            var days = Math.floor(seconds / 86400);
            var hours = Math.floor((seconds % 86400) / 3600);
            var minutes = Math.floor((seconds % 3600) / 60);
            var parts = [];
            if (days > 0) parts.push(days + text('unit_d'));
            if (days > 0 || hours > 0) parts.push(hours + text('unit_h'));
            parts.push(minutes + text('unit_m'));
            if (days === 0) parts.push((seconds % 60) + text('unit_s'));
            countdown.textContent = text('countdown', { time: parts.join(' ') });
        }

        timer = setInterval(tick, 1000);
        tick();
    }

    // ------------------------------------------------------------------
    // PIN: the same rules as the server (app/pins.py)
    // ------------------------------------------------------------------

    function weakPin(pin, playerId) {
        if (!/^[0-9]{4,8}$/.test(pin)) return 'format';
        var index;
        var same = true;
        var up = true;
        var down = true;
        for (index = 1; index < pin.length; index++) {
            var step = (Number(pin.charAt(index)) - Number(pin.charAt(index - 1)) + 10) % 10;
            if (pin.charAt(index) !== pin.charAt(0)) same = false;
            if (step !== 1) up = false;
            if (step !== 9) down = false;
        }
        if (same) return 'same';
        if (up || down) return 'sequence';
        for (var size = 1; size <= pin.length / 2; size++) {
            if (pin.length % size === 0 && new Array(pin.length / size + 1).join(pin.slice(0, size)) === pin) {
                return 'pattern';
            }
        }
        var reversed = pin.split('').reverse().join('');
        if (pin.length % 2 === 0) {
            var doubled = true;
            for (index = 0; index < pin.length; index += 2) {
                if (pin.charAt(index) !== pin.charAt(index + 1)) doubled = false;
            }
            if (doubled || pin === reversed) return 'pattern';
        }
        if (playerId && (playerId.indexOf(pin) !== -1 || playerId.indexOf(reversed) !== -1)) return 'player_id';
        return '';
    }

    // ------------------------------------------------------------------
    // Sign-up form, one step at a time
    // ------------------------------------------------------------------

    function duration(totalMinutes) {
        var parts = [];
        var days = Math.floor(totalMinutes / 1440);
        var hours = Math.floor((totalMinutes % 1440) / 60);
        var minutes = totalMinutes % 60;
        if (days > 0) parts.push(days + text('unit_d'));
        if (hours > 0) parts.push(hours + text('unit_h'));
        if (minutes > 0 || !parts.length) parts.push(minutes + text('unit_m'));
        return parts.join(' ');
    }

    function grouped(number) {
        return String(number).replace(/\B(?=(\d{3})+(?!\d))/g, ',');
    }

    function initWizard(form) {
        var steps = $all('.step', form);
        var back = $('#btn-back', form);
        var next = $('#btn-next', form);
        var send = $('#btn-send', form);
        var bar = $('#progress-bar', form);
        var progressText = $('#progress-text', form);
        var serverErrors = $('#server-errors');
        var sendLabel = send.textContent;
        var current = null;

        function dayOf(step) {
            return step.getAttribute('data-day') || '';
        }

        function activeSteps() {
            return steps.filter(function (step) {
                if (!dayOf(step)) return true;
                var box = $('#day-' + dayOf(step), form);
                return !!box && box.checked;
            });
        }

        function stepNamed(name) {
            for (var index = 0; index < steps.length; index++) {
                if (steps[index].getAttribute('data-step') === name) return steps[index];
            }
            return null;
        }

        function showError(step, message) {
            var box = $('.step-error', step);
            if (!box) return;
            box.textContent = message || '';
            box.hidden = !message;
        }

        function amountOf(wrapper) {
            var total = 0;
            $all('input', wrapper).forEach(function (input) {
                var value = parseInt(westernDigits(input.value), 10) || 0;
                var part = input.getAttribute('data-part');
                total += value * (part === 'd' ? 1440 : part === 'h' ? 60 : 1);
            });
            return total;
        }

        function checkedSlots(scope) {
            return $all('.slot input', scope).filter(function (input) { return input.checked; });
        }

        // ---- Favorite times: up to a few of the ticked times ----

        function favoriteInputs(step) {
            return $all('.fav input', step);
        }

        function checkedFavorites(step) {
            return favoriteInputs(step).filter(function (input) { return input.checked; });
        }

        // Count, and no more than the maximum: the other chips are switched off
        function updateFavorites(step) {
            var box = $('[data-favorites]', step);
            if (!box) return;
            var max = Number(box.getAttribute('data-max')) || 3;
            var inputs = favoriteInputs(step);
            var count = checkedFavorites(step).length;
            inputs.forEach(function (input) {
                input.disabled = !input.checked && count >= max;
            });
            var label = $('.fav-count', box);
            if (label) label.textContent = inputs.length ? count + '/' + max : '';
            var none = $('.fav-empty', box);
            if (none) none.hidden = inputs.length > 0;
        }

        // One chip per ticked time; a favorite stays one while its time stays ticked
        function buildFavorites(step) {
            var box = $('[data-favorites]', step);
            if (!box) return;
            var holder = $('.fav-slots', box);
            var max = Number(box.getAttribute('data-max')) || 3;
            var keep = {};
            if (box.getAttribute('data-initial') !== null) {
                // First time: the favorites the player chose before
                box.getAttribute('data-initial').split(',').forEach(function (value) {
                    if (value !== '') keep[value] = true;
                });
                box.removeAttribute('data-initial');
            } else {
                checkedFavorites(step).forEach(function (input) { keep[input.value] = true; });
            }
            empty(holder);
            var count = 0;
            checkedSlots(step).forEach(function (input) {
                var time = $('.t', input.parentNode);
                var chip = make('label', 'fav');
                var box2 = doc.createElement('input');
                box2.setAttribute('type', 'checkbox');
                box2.setAttribute('name', 'favorites_' + step.getAttribute('data-day'));
                box2.setAttribute('value', input.value);
                box2.value = input.value;
                if (keep[input.value] && count < max) {
                    box2.checked = true;
                    count += 1;
                }
                var copy = make('span', 't');
                copy.setAttribute('dir', 'ltr');
                copy.setAttribute('data-start', time.getAttribute('data-start'));
                copy.setAttribute('data-end', time.getAttribute('data-end'));
                chip.appendChild(box2);
                chip.appendChild(copy);
                holder.appendChild(chip);
            });
            relabel(holder);
            updateFavorites(step);
        }

        function validate(step) {
            var name = step.getAttribute('data-step');
            if (name === 'who') {
                var playerId = westernDigits($('#player_id', form).value.trim());
                if (!/^[0-9]{1,20}$/.test(playerId)) return text('err_player_id');
                if (!$('#player_name', form).value.trim()) return text('err_player_name');
                var pin = $('#pin', form);
                if (pin) {
                    var reason = weakPin(westernDigits(pin.value.trim()), playerId);
                    if (reason) return text('pin_' + reason);
                }
                return '';
            }
            if (name === 'days') {
                return activeSteps().some(dayOf) ? '' : text('err_choose_day');
            }
            if (dayOf(step)) {
                var total = 0;
                $all('.amount', step).forEach(function (wrapper) { total += amountOf(wrapper); });
                if (total <= 0) return text('err_no_resources');
                if (!checkedSlots(step).length) return text('err_pick_slot');
            }
            return '';
        }

        function updateCounts(step) {
            var count = checkedSlots(step).length;
            var label = $('.slot-count', step);
            if (label) label.textContent = count ? text('selected', { n: count }) : '';
            $all('.slot-block', step).forEach(function (block) {
                var inputs = $all('.slot input', block);
                var button = $('[data-block-toggle]', block);
                if (!button) return;
                var all = inputs.length > 0 && inputs.every(function (input) { return input.checked; });
                button.textContent = all ? text('none') : text('all');
            });
        }

        function addFact(list, label, value) {
            var row = make('div');
            row.appendChild(make('dt', '', label));
            var cell = make('dd', '', value);
            row.appendChild(cell);
            list.appendChild(row);
            return cell;
        }

        function reviewBlock(title, stepName) {
            var block = make('div', 'review-block');
            var head = make('div', 'review-head');
            head.appendChild(make('span', 'review-title', title));
            var change = make('button', 'chip-btn', text('change'));
            change.setAttribute('type', 'button');
            change.setAttribute('data-goto', stepName);
            head.appendChild(change);
            block.appendChild(head);
            return block;
        }

        function buildReview() {
            var box = $('#review', form);
            if (!box) return;
            empty(box);

            var who = reviewBlock(text('player'), 'who');
            var name = $('#player_name', form).value.trim();
            var alliance = $('#alliance_name', form).value.trim();
            var nameLine = make('div');
            if (alliance) {
                var tag = make('span', 'tag');
                tag.appendChild(make('bdi', '', '[' + alliance + ']'));
                nameLine.appendChild(tag);
                nameLine.appendChild(doc.createTextNode(' '));
            }
            nameLine.appendChild(make('bdi', '', name));
            who.appendChild(nameLine);
            var idLine = make('div', 'muted small', text('id_short') + ' ');
            idLine.appendChild(make('bdi', '', westernDigits($('#player_id', form).value.trim())));
            who.appendChild(idLine);
            box.appendChild(who);

            activeSteps().forEach(function (step) {
                if (!dayOf(step)) return;
                var block = reviewBlock(step.getAttribute('data-title'), step.getAttribute('data-step'));
                var list = make('dl', 'facts');
                $all('.amount', step).forEach(function (wrapper) {
                    var amount = amountOf(wrapper);
                    if (!amount) return;
                    addFact(list, wrapper.getAttribute('data-label'),
                        wrapper.getAttribute('data-kind') === 'time' ? duration(amount) : grouped(amount));
                });
                var slots = checkedSlots(step);
                var cell = addFact(list, text('available') + ' (' + slots.length + ')', '');
                cell.className = 'ranges';
                var ranges = [];
                slots.forEach(function (input) {
                    var time = $('.t', input.parentNode);
                    var start = Number(time.getAttribute('data-start'));
                    var end = Number(time.getAttribute('data-end'));
                    var last = ranges[ranges.length - 1];
                    if (last && last[1] === start) last[1] = end;
                    else ranges.push([start, end]);
                });
                ranges.forEach(function (range) {
                    var time = make('span', 't');
                    time.setAttribute('dir', 'ltr');
                    time.setAttribute('data-start', range[0]);
                    time.setAttribute('data-end', range[1]);
                    cell.appendChild(time);
                });
                var favorites = checkedFavorites(step);
                if (favorites.length) {
                    var favoriteCell = addFact(list, text('favorites'), '');
                    favoriteCell.className = 'ranges ranges-favorite';
                    favorites.forEach(function (input) {
                        var source = $('.t', input.parentNode);
                        var time = make('span', 't');
                        time.setAttribute('dir', 'ltr');
                        time.setAttribute('data-start', source.getAttribute('data-start'));
                        time.setAttribute('data-end', source.getAttribute('data-end'));
                        favoriteCell.appendChild(time);
                    });
                }
                block.appendChild(list);
                box.appendChild(block);
            });
            relabel(box);
        }

        function show(step, quiet) {
            var list = activeSteps();
            var index = list.indexOf(step);
            if (index === -1) {
                index = 0;
                step = list[0];
            }
            // Coming from another step: slide in from the side it comes from
            var from = list.indexOf(current);
            var moved = !quiet && current && current !== step;
            steps.forEach(function (other) {
                other.classList.remove('step-forward');
                other.classList.remove('step-back');
                if (other === step) other.classList.add('is-current');
                else other.classList.remove('is-current');
            });
            if (moved) step.classList.add(index < from ? 'step-back' : 'step-forward');
            current = step;
            var last = index === list.length - 1;
            back.hidden = index === 0;
            next.hidden = last;
            send.hidden = !last;
            // Before a day is ticked, count one day anyway: everyone fills in at
            // least one, so the total does not jump from 3 to 4 at the second step
            var hasDay = list.some(function (item) { return !!dayOf(item); });
            var total = list.length + (hasDay || !steps.some(function (item) { return !!dayOf(item); }) ? 0 : 1);
            if (bar) bar.style.width = Math.round(((index + 1) / total) * 100) + '%';
            if (progressText) progressText.textContent = text('step_of', { n: index + 1, total: total });
            if (step.getAttribute('data-step') === 'review') buildReview();
            if (!quiet) {
                if (serverErrors) serverErrors.hidden = true;
                window.scrollTo(0, 0);
            }
        }

        function goNext() {
            var message = validate(current);
            showError(current, capitalize(message));
            if (message) {
                var box = $('.step-error', current);
                if (box && box.scrollIntoView) box.scrollIntoView({ block: 'center' });
                return;
            }
            var list = activeSteps();
            show(list[list.indexOf(current) + 1] || list[list.length - 1]);
        }

        function goBack() {
            var list = activeSteps();
            show(list[Math.max(list.indexOf(current) - 1, 0)]);
        }

        next.addEventListener('click', goNext);
        back.addEventListener('click', goBack);

        form.addEventListener('click', function (event) {
            var target = event.target;
            var toggle = target.closest ? target.closest('[data-block-toggle]') : null;
            if (toggle) {
                var block = toggle.closest('.slot-block');
                var inputs = $all('.slot input', block);
                var all = inputs.every(function (input) { return input.checked; });
                inputs.forEach(function (input) { input.checked = !all; });
                updateCounts(toggle.closest('.step'));
                buildFavorites(toggle.closest('.step'));
                return;
            }
            var jump = target.closest ? target.closest('[data-goto]') : null;
            if (jump) {
                var destination = stepNamed(jump.getAttribute('data-goto'));
                if (destination) show(destination);
            }
        });

        form.addEventListener('change', function (event) {
            var target = event.target;
            var step = target.closest ? target.closest('.step') : null;
            if (!step) return;
            if (target.name === 'days') {
                showError(step, '');
                show(current, true); // the number of steps changed
            } else if (dayOf(step)) {
                if (target.closest('.fav')) {
                    updateFavorites(step);
                } else {
                    updateCounts(step);
                    if (target.closest('.slot')) buildFavorites(step);
                }
            }
        });

        form.addEventListener('submit', function (event) {
            var list = activeSteps();
            if (current !== list[list.length - 1]) {
                // Enter on an earlier step means "next", not "send"
                event.preventDefault();
                goNext();
                return;
            }
            for (var index = 0; index < list.length; index++) {
                var message = validate(list[index]);
                if (message) {
                    event.preventDefault();
                    show(list[index]);
                    showError(list[index], capitalize(message));
                    return;
                }
            }
            send.disabled = true;
            send.textContent = send.getAttribute('data-sending') || sendLabel;
        });

        // Coming back with the browser's Back button: the button works again
        window.addEventListener('pageshow', function () {
            send.disabled = false;
            send.textContent = sendLabel;
        });

        steps.forEach(function (step) {
            if (!dayOf(step)) return;
            updateCounts(step);
            buildFavorites(step);
        });

        form.classList.add('wizard');
        // Changing a registration starts at the overview; when no day is ticked
        // (the player's days were switched off) it starts at the day choice.
        var editing = form.getAttribute('data-edit') === '1';
        var first = stepNamed(form.getAttribute('data-error-step')) ||
            (editing ? stepNamed(activeSteps().some(dayOf) ? 'review' : 'days') : null) ||
            steps[0];
        show(first, true);
    }

    // ------------------------------------------------------------------
    // Player lookup: name, avatar and alliance for a Player ID, plus a hint
    // when that ID is already signed up
    // ------------------------------------------------------------------

    function initLookup(form) {
        var idInput = $('#player_id', form);
        if (!idInput || idInput.readOnly || !window.fetch) return;
        var nameInput = $('#player_name', form);
        var allianceInput = $('#alliance_name', form);
        var status = $('#fetch-status', form);
        var avatar = $('#player-avatar', form);
        var placeholder = $('#avatar-placeholder', form);
        var avatarUrl = $('#avatar_url_input', form);
        var hint = $('#registered-hint', form);
        var lookupOn = form.getAttribute('data-lookup') === '1';
        var lastId = '';

        function setStatus(message, kind) {
            status.textContent = message;
            status.className = 'status' + (kind ? ' status-' + kind : '');
        }

        function resetAvatar() {
            avatarUrl.value = '';
            avatar.hidden = true;
            avatar.removeAttribute('src');
            placeholder.hidden = false;
        }

        function lookup() {
            var playerId = westernDigits(idInput.value.trim());
            if (!/^[0-9]+$/.test(playerId)) {
                setStatus('', '');
                resetAvatar();
                hint.hidden = true;
                lastId = '';
                return;
            }
            if (playerId === lastId) return;
            lastId = playerId;
            if (lookupOn) setStatus(text('fetching'), 'busy');
            window.fetch('/api/proxy/player', {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                    'X-CSRFToken': $('input[name="csrf_token"]', form).value
                },
                body: JSON.stringify({ fid: playerId })
            }).then(function (response) {
                return response.json().catch(function () { return {}; }).then(function (data) {
                    return { ok: response.ok, status: response.status, data: data || {} };
                });
            }).then(function (result) {
                if (westernDigits(idInput.value.trim()) !== playerId) return; // the ID changed meanwhile
                var data = result.data;
                hint.hidden = !data.registered;
                if (data.lookup === false) {
                    setStatus('', ''); // no lookup configured: the player types the name
                    return;
                }
                if (result.ok) {
                    if (data.nickname) nameInput.value = data.nickname;
                    if (data.alliance && !allianceInput.value.trim()) allianceInput.value = data.alliance;
                    if (data.avatar_url) {
                        avatarUrl.value = data.avatar_url;
                        avatar.setAttribute('src', data.avatar_url);
                        avatar.hidden = false;
                        placeholder.hidden = true;
                    } else {
                        resetAvatar();
                    }
                    setStatus(text('found'), 'ok');
                } else {
                    resetAvatar();
                    setStatus(result.status === 404 ? text('not_found') : text('lookup_unavailable'), 'warn');
                    if (result.status !== 404) lastId = ''; // allow another try
                }
            }).catch(function () {
                lastId = '';
                resetAvatar();
                setStatus(lookupOn ? text('lookup_unavailable') : '', 'warn');
            });
        }

        idInput.addEventListener('change', lookup);
        idInput.addEventListener('blur', lookup);
    }

    // ------------------------------------------------------------------
    // Schedule: one day at a time, tap a name to copy the Player ID
    // ------------------------------------------------------------------

    function initTabs() {
        var tabs = $all('[data-tab]');
        if (!tabs.length) return;
        var panels = $all('[data-panel]');

        function select(name) {
            tabs.forEach(function (tab) {
                var on = tab.getAttribute('data-tab') === name;
                tab.setAttribute('aria-selected', on ? 'true' : 'false');
                // Only the chosen tab is in the Tab order; the arrow keys reach the rest
                tab.setAttribute('tabindex', on ? '0' : '-1');
            });
            panels.forEach(function (panel) {
                panel.hidden = panel.getAttribute('data-panel') !== name;
            });
        }

        tabs.forEach(function (tab, index) {
            tab.addEventListener('click', function () { select(tab.getAttribute('data-tab')); });
            tab.addEventListener('keydown', function (event) {
                var rtl = doc.documentElement.getAttribute('dir') === 'rtl';
                var target = -1;
                if (event.key === 'ArrowRight') target = index + (rtl ? -1 : 1);
                else if (event.key === 'ArrowLeft') target = index + (rtl ? 1 : -1);
                else if (event.key === 'Home') target = 0;
                else if (event.key === 'End') target = tabs.length - 1;
                else return;
                event.preventDefault();
                target = (target + tabs.length) % tabs.length;
                select(tabs[target].getAttribute('data-tab'));
                tabs[target].focus();
            });
        });

        // Start on the day with the visitor's own slot, otherwise the first day
        var mine = $('.is-me');
        var panel = mine && mine.closest ? mine.closest('[data-panel]') : null;
        select(panel ? panel.getAttribute('data-panel') : tabs[0].getAttribute('data-tab'));
    }

    function copyText(value) {
        if (window.navigator && window.navigator.clipboard && window.navigator.clipboard.writeText) {
            return window.navigator.clipboard.writeText(value);
        }
        return new Promise(function (resolve, reject) {
            var area = doc.createElement('textarea');
            area.value = value;
            area.setAttribute('readonly', '');
            area.style.position = 'fixed';
            area.style.opacity = '0';
            doc.body.appendChild(area);
            area.select();
            var done = false;
            try {
                done = doc.execCommand('copy');
            } catch (error) {
                done = false;
            }
            doc.body.removeChild(area);
            if (done) resolve();
            else reject(new Error('copy failed'));
        });
    }

    // ------------------------------------------------------------------
    // Small things that work on every page
    // ------------------------------------------------------------------

    doc.addEventListener('click', function (event) {
        var target = event.target;
        if (!target || !target.closest) return;

        var zone = target.closest('[data-tz]');
        if (zone) {
            setTz(zone.getAttribute('data-tz'));
            return;
        }

        var pinToggle = target.closest('[data-toggle-pin]');
        if (pinToggle) {
            var field = doc.getElementById(pinToggle.getAttribute('aria-controls'));
            if (field) {
                var reveal = field.getAttribute('type') === 'password';
                field.setAttribute('type', reveal ? 'text' : 'password');
                pinToggle.textContent = pinToggle.getAttribute(reveal ? 'data-hide' : 'data-show');
            }
            return;
        }

        var copy = target.closest('[data-copy]');
        if (copy) {
            var state = $('.sched-state', copy);
            copyText(copy.getAttribute('data-copy')).then(function () {
                if (!state || state.getAttribute('data-original') !== null) return;
                state.setAttribute('data-original', state.textContent);
                state.textContent = copy.getAttribute('data-copied');
                setTimeout(function () {
                    state.textContent = state.getAttribute('data-original');
                    state.removeAttribute('data-original');
                }, 1500);
            }).catch(function () { /* copying not allowed: nothing to show */ });
            return;
        }

        // Close the language menu when tapping outside it
        $all('details.lang[open]').forEach(function (menu) {
            if (!menu.contains(target)) menu.removeAttribute('open');
        });
    });

    // Number fields: digits only. Arabic, Persian and full-width digits are
    // turned into 0-9 instead of being thrown away.
    function cleanDigits(event) {
        var target = event.target;
        if (!target || !target.hasAttribute || !target.hasAttribute('data-digits')) return;
        if (event.isComposing) return; // an input method is still composing: wait for the result
        var digits = westernDigits(target.value).replace(/[^0-9]/g, '');
        if (digits !== target.value) target.value = digits;
    }
    doc.addEventListener('input', cleanDigits);
    doc.addEventListener('compositionend', cleanDigits);
    doc.addEventListener('change', cleanDigits);

    doc.documentElement.classList.add('js');
    initTimes();
    initCountdown();
    initTabs();

    var form = $('#signup');
    if (form) {
        try {
            initWizard(form);
        } catch (error) {
            // Something unexpected: fall back to the whole form on one page
            form.classList.remove('wizard');
            $all('#btn-back, #btn-next, .progress, #progress-text', form).forEach(function (node) { node.hidden = true; });
            var sendButton = $('#btn-send', form);
            if (sendButton) sendButton.hidden = false;
            if (window.console && window.console.error) window.console.error(error);
        }
        initLookup(form);
    }

    // For the automated checks only
    window.kvkTest = { weakPin: weakPin, duration: duration, grouped: grouped, clock: clock, westernDigits: westernDigits };
})();
