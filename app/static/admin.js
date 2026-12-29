/* Admin dashboard of the KvK planner: day tabs, the heatmap with its slot
   details, sorting and searching the tables, copying the schedule as text,
   and saving most forms without reloading the whole page. */
(function () {
    'use strict';

    var doc = document;
    var TAB_KEY = 'admin_active_tab';
    // The slot that is selected in the heatmap, per day: stays selected when
    // the page content is refreshed after an action
    var selected = {};

    function $(selector, scope) {
        return (scope || doc).querySelector(selector);
    }

    function $all(selector, scope) {
        return Array.prototype.slice.call((scope || doc).querySelectorAll(selector));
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

    function remember(key, value) {
        try {
            window.localStorage.setItem(key, value);
        } catch (error) { /* private mode: not remembered */ }
    }

    function recall(key) {
        try {
            return window.localStorage.getItem(key);
        } catch (error) {
            return null;
        }
    }

    // ------------------------------------------------------------------
    // Day tabs
    // ------------------------------------------------------------------

    function activateTab(name) {
        var tabs = $all('[data-tab]');
        if (!tabs.length) return;
        if (!tabs.some(function (tab) { return tab.getAttribute('data-tab') === name; })) {
            name = tabs[0].getAttribute('data-tab');
        }
        tabs.forEach(function (tab) {
            var on = tab.getAttribute('data-tab') === name;
            tab.setAttribute('aria-selected', on ? 'true' : 'false');
            // Only the chosen tab is in the Tab order; the arrow keys reach the rest
            tab.setAttribute('tabindex', on ? '0' : '-1');
        });
        $all('[data-panel]').forEach(function (panel) {
            panel.hidden = panel.getAttribute('data-panel') !== name;
        });
        remember(TAB_KEY, name);
    }

    // ------------------------------------------------------------------
    // Heatmap: tap a slot to see who can make it
    // ------------------------------------------------------------------

    function dayData(day) {
        var drawer = doc.getElementById('drawer-' + day);
        if (!drawer) return null;
        var data = { drawer: drawer, players: {}, assignments: {}, times: [] };
        try {
            data.players = JSON.parse(drawer.getAttribute('data-slot-players') || '{}');
            data.assignments = JSON.parse(drawer.getAttribute('data-assignments') || '{}');
            data.times = JSON.parse(drawer.getAttribute('data-slot-times') || '[]');
        } catch (error) { /* shown as an empty slot */ }
        return data;
    }

    function playerLabel(player) {
        return (player.alliance_name ? '[' + player.alliance_name + '] ' : '') + (player.player_name || '');
    }

    // A small form that is sent like every other form on the page
    function actionForm(action, fields, label, className, confirmText) {
        var form = make('form');
        form.setAttribute('method', 'POST');
        form.setAttribute('action', action);
        if (confirmText) form.setAttribute('data-confirm', confirmText);
        var token = $('#admin-urls');
        fields.csrf_token = token ? token.getAttribute('data-csrf') : '';
        Object.keys(fields).forEach(function (name) {
            var input = make('input');
            input.setAttribute('type', 'hidden');
            input.setAttribute('name', name);
            input.setAttribute('value', fields[name]);
            form.appendChild(input);
        });
        var button = make('button', 'btn btn-tiny ' + (className || ''), label);
        button.setAttribute('type', 'submit');
        form.appendChild(button);
        return form;
    }

    function field(form, id, name, label, attributes) {
        var wrap = make('div', 'field');
        var title = make('label', '', label);
        title.setAttribute('for', id);
        var input = make('input', 'input input-small');
        input.setAttribute('type', 'text');
        input.setAttribute('id', id);
        input.setAttribute('name', name);
        input.setAttribute('autocomplete', 'off');
        Object.keys(attributes || {}).forEach(function (key) {
            input.setAttribute(key, attributes[key]);
        });
        wrap.appendChild(title);
        wrap.appendChild(input);
        form.appendChild(wrap);
        return input;
    }

    // "+ Add player manually": put someone who did not sign up into this slot
    function addPlayerBlock(day, index, time, assignment, urls) {
        var block = make('div', 'drawer-add');
        var open = make('button', 'btn btn-small', '+ Add player manually');
        open.setAttribute('type', 'button');
        open.setAttribute('aria-expanded', 'false');
        block.appendChild(open);

        var form = make('form', 'drawer-add-form');
        form.hidden = true;
        form.setAttribute('method', 'POST');
        form.setAttribute('action', urls.getAttribute('data-add') || '');
        if (assignment) {
            form.setAttribute('data-confirm', 'This slot is already assigned to ' + assignment.player_name + '. Replace with the player you add?');
        }
        var hidden = { csrf_token: urls.getAttribute('data-csrf') || '', day_type: day, slot_index: index };
        Object.keys(hidden).forEach(function (name) {
            var input = make('input');
            input.setAttribute('type', 'hidden');
            input.setAttribute('name', name);
            input.setAttribute('value', hidden[name]);
            form.appendChild(input);
        });
        var lookup = urls.getAttribute('data-lookup') === '1';
        form.appendChild(make('p', 'hint', 'For a player who did not sign up. Enter the Player ID, the name, or both. '
            + (lookup ? 'With a Player ID the name is looked up for you. ' : '')
            + 'The slot is locked for the player right away.'));
        var fields = make('div', 'drawer-add-fields');
        var id = field(fields, 'add-id-' + day, 'player_id', 'Player ID', { inputmode: 'numeric', maxlength: '20' });
        var name = field(fields, 'add-name-' + day, 'player_name', lookup ? 'Name (optional with an ID)' : 'Name', { maxlength: '60' });
        field(fields, 'add-alliance-' + day, 'alliance_name', 'Alliance (optional)', { maxlength: '20' });
        form.appendChild(fields);
        var submit = make('button', 'btn btn-small btn-primary', 'Add to ' + time[0] + '-' + time[1]);
        submit.setAttribute('type', 'submit');
        submit.disabled = true;
        form.appendChild(submit);
        block.appendChild(form);

        function check() {
            submit.disabled = !(id.value.trim() || name.value.trim());
        }
        id.addEventListener('input', check);
        name.addEventListener('input', check);
        open.addEventListener('click', function () {
            form.hidden = !form.hidden;
            open.setAttribute('aria-expanded', form.hidden ? 'false' : 'true');
            if (!form.hidden) id.focus();
        });
        return block;
    }

    function selectSlot(day, index) {
        var data = dayData(day);
        if (!data) return;
        var urls = $('#admin-urls');
        var time = data.times[index] || ['', ''];
        var players = (data.players[index] || []).slice().sort(function (a, b) {
            return (b.resources || 0) - (a.resources || 0);
        });
        var assignment = data.assignments[index] || null;
        selected[day] = index;

        $('.drawer-title', data.drawer).textContent = time[0] + '-' + time[1] + ' UTC';
        var count = $('.drawer-count', data.drawer);
        count.textContent = players.length + (players.length === 1 ? ' player can make it' : ' players can make it');
        count.className = 'drawer-count pill' + (players.length ? ' pill-gold' : '');

        var body = $('.drawer-body', data.drawer);
        empty(body);

        if (assignment) {
            var row = make('div', 'drawer-row is-assigned' + (assignment.is_locked ? ' is-locked' : ''));
            var name = make('div', 'drawer-name');
            name.appendChild(make('span', 'muted small', assignment.is_locked ? 'Locked for ' : 'Assigned to '));
            name.appendChild(make('bdi', '', playerLabel(assignment)));
            if (assignment.is_vip) {
                name.appendChild(doc.createTextNode(' '));
                name.appendChild(make('span', 'pill pill-gold', 'VIP'));
            }
            row.appendChild(name);
            var side = make('div', 'drawer-side');
            side.appendChild(assignment.is_locked
                ? actionForm(urls.getAttribute('data-unlock'), { day_type: day, slot_index: index }, 'Unlock', '')
                : actionForm(urls.getAttribute('data-confirm-slot'), { day_type: day, slot_index: index }, 'Lock', 'btn-ok'));
            row.appendChild(side);
            body.appendChild(row);
        }

        if (!players.length) {
            body.appendChild(make('p', 'hint', 'No player ticked this slot.'));
        }
        players.forEach(function (player) {
            var row = make('div', 'drawer-row');
            var name = make('div', 'drawer-name');
            name.appendChild(make('bdi', '', playerLabel(player)));
            if (player.vip) {
                name.appendChild(doc.createTextNode(' '));
                name.appendChild(make('span', 'pill pill-gold', 'VIP'));
            }
            if (player.favorite) {
                name.appendChild(doc.createTextNode(' '));
                name.appendChild(make('span', 'pill pill-gold', '\u2605 Favorite'));
            }
            row.appendChild(name);
            var side = make('div', 'drawer-side');
            side.appendChild(make('span', 'points', Math.round(player.resources || 0).toLocaleString('en-US') + ' pts'));
            var isHere = assignment && String(assignment.submission_id) === String(player.submission_id);
            if (!isHere) {
                side.appendChild(actionForm(
                    urls.getAttribute('data-assign'),
                    { submission_id: player.submission_id, slot_index: index },
                    'Assign', 'btn-primary',
                    assignment ? 'This slot is already assigned to ' + assignment.player_name + '. Replace with ' + player.player_name + '?' : ''
                ));
            }
            row.appendChild(side);
            body.appendChild(row);
        });

        // Under the list, outside the part that scrolls
        var oldAdd = $('.drawer-add', data.drawer);
        if (oldAdd) data.drawer.removeChild(oldAdd);
        data.drawer.appendChild(addPlayerBlock(day, index, time, assignment, urls));

        // Every day keeps its own selected slot
        $all('.cell').forEach(function (cell) {
            if (cell.getAttribute('data-day') === day) cell.classList.remove('is-selected');
        });
        var cell = $('[data-cell="' + day + '-' + index + '"]');
        if (cell) cell.classList.add('is-selected');
    }

    // ------------------------------------------------------------------
    // Tables: search and sort. A table row is everything marked data-row
    // (a submission is a <tbody> holding the player and the details row).
    // ------------------------------------------------------------------

    function mainRow(unit) {
        return unit.tagName === 'TR' ? unit : $('tr', unit);
    }

    function filterTable(input) {
        var table = doc.getElementById(input.getAttribute('data-filter'));
        if (!table) return;
        var needle = input.value.trim().toUpperCase();
        $all('[data-row]', table).forEach(function (unit) {
            var haystack = (mainRow(unit).getAttribute('data-search') || mainRow(unit).textContent || '').toUpperCase();
            unit.hidden = needle !== '' && haystack.indexOf(needle) === -1;
        });
    }

    function sortTable(button) {
        var table = button.closest('table');
        var column = Number(button.getAttribute('data-sort'));
        var numeric = button.getAttribute('data-numeric') !== null;
        var descending = button.getAttribute('data-direction') === 'asc';
        // First click: numbers from high to low, text from A to Z
        if (button.getAttribute('data-direction') === null) descending = numeric;
        $all('.sort', table).forEach(function (other) { other.removeAttribute('data-direction'); });
        button.setAttribute('data-direction', descending ? 'desc' : 'asc');

        function key(unit) {
            var cell = mainRow(unit).cells[column];
            if (!cell) return numeric ? 0 : '';
            var value = cell.getAttribute('data-value');
            if (value === null) value = cell.textContent.trim();
            return numeric ? (parseFloat(value) || 0) : value.toLowerCase();
        }

        var units = $all('[data-row]', table);
        if (!units.length) return;
        var parent = units[0].parentNode;
        units.map(function (unit, position) {
            return { unit: unit, key: key(unit), position: position };
        }).sort(function (a, b) {
            if (a.key < b.key) return descending ? 1 : -1;
            if (a.key > b.key) return descending ? -1 : 1;
            return a.position - b.position;
        }).forEach(function (entry) {
            parent.appendChild(entry.unit);
        });
    }

    // ------------------------------------------------------------------
    // Copy text (the schedule) to the clipboard
    // ------------------------------------------------------------------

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

    function flashButton(button, message) {
        if (button.getAttribute('data-label') !== null) return;
        button.setAttribute('data-label', button.textContent);
        button.textContent = message;
        setTimeout(function () {
            button.textContent = button.getAttribute('data-label');
            button.removeAttribute('data-label');
        }, 1600);
    }

    // ------------------------------------------------------------------
    // Forms: most are sent in the background, after which the part of the
    // page with the schedule and the sign-ups is refreshed
    // ------------------------------------------------------------------

    // What is open and typed in the part of the page that gets refreshed
    function pageState() {
        var open = $all('#admin-dynamic-content details[open][id]');
        $all('#admin-dynamic-content [data-shelf]').forEach(function (shelf) {
            if (!shelf.hidden) open.push(shelf);
        });
        return {
            open: open.map(function (node) { return node.id; }),
            filters: $all('#admin-dynamic-content [data-filter]').map(function (input) { return [input.id, input.value]; })
        };
    }

    // Replace what is inside `target` by what is inside `source` (from the freshly loaded page)
    function replaceContent(target, source) {
        empty(target);
        while (source.firstChild) target.appendChild(source.firstChild);
    }

    function restore(state) {
        state.open.forEach(function (id) {
            var node = id ? doc.getElementById(id) : null;
            if (!node) return;
            if (node.tagName === 'DETAILS') node.setAttribute('open', '');
            else node.hidden = false;
        });
        state.filters.forEach(function (pair) {
            var input = pair[0] ? doc.getElementById(pair[0]) : null;
            if (input && pair[1]) {
                input.value = pair[1];
                filterTable(input);
            }
        });
        activateTab(recall(TAB_KEY));
        Object.keys(selected).forEach(function (day) {
            if (doc.getElementById('drawer-' + day)) selectSlot(day, selected[day]);
        });
    }

    function sendForm(form) {
        var button = $('button[type="submit"]', form);
        if (button) button.disabled = true;
        var state = pageState();
        var token = $('input[name="csrf_token"]', form);
        return window.fetch(form.getAttribute('action'), {
            method: 'POST',
            body: new window.FormData(form),
            credentials: 'same-origin',
            headers: { 'X-Requested-With': 'XMLHttpRequest', 'X-CSRFToken': token ? token.value : '' }
        }).then(function (response) {
            if (!response.ok) throw new Error('status ' + response.status);
            return response.text();
        }).then(function (html) {
            var fresh = new window.DOMParser().parseFromString(html, 'text/html');
            var content = fresh.getElementById('admin-dynamic-content');
            if (!content) throw new Error('no content');
            replaceContent(doc.getElementById('admin-dynamic-content'), content);
            var messages = fresh.getElementById('admin-flash');
            var here = doc.getElementById('admin-flash');
            if (messages && here) replaceContent(here, messages);
            restore(state);
        }).catch(function () {
            // Anything unexpected (logged out, no connection): show the real page
            window.location.reload();
        });
    }

    doc.addEventListener('submit', function (event) {
        var form = event.target;
        if (!form || form.tagName !== 'FORM') return;
        var question = form.getAttribute('data-confirm');
        if (question && !window.confirm(question)) {
            event.preventDefault();
            return;
        }
        if ((form.getAttribute('method') || '').toUpperCase() !== 'POST') return;
        if (form.hasAttribute('data-no-ajax') || !window.fetch || !window.DOMParser) return;
        event.preventDefault();
        sendForm(form);
    });

    doc.addEventListener('click', function (event) {
        var target = event.target;
        if (!target || !target.closest) return;

        var tab = target.closest('[data-tab]');
        if (tab) {
            activateTab(tab.getAttribute('data-tab'));
            return;
        }

        var cell = target.closest('[data-cell]');
        if (cell) {
            selectSlot(cell.getAttribute('data-day'), Number(cell.getAttribute('data-index')));
            return;
        }

        var sort = target.closest('.sort');
        if (sort) {
            sortTable(sort);
            return;
        }

        var copy = target.closest('[data-copy-text]');
        if (copy) {
            copyText(copy.getAttribute('data-copy-text')).then(function () {
                flashButton(copy, 'Copied');
            }).catch(function () {
                flashButton(copy, 'Copying is not allowed here');
            });
            return;
        }

        var close = target.closest('[data-dismiss]');
        if (close) {
            var notice = close.closest('.notice');
            if (notice && notice.parentNode) notice.parentNode.removeChild(notice);
            return;
        }

        // A player's row opens the details (times, changing the amounts);
        // the buttons, fields and links in the row keep doing their own thing
        var toggle = target.closest('button[data-toggle-shelf]');
        var row = target.closest('.sub-main');
        var shelfId = null;
        if (toggle) shelfId = toggle.getAttribute('data-toggle-shelf');
        else if (row && !target.closest('input, button, select, a, form, label')) shelfId = row.getAttribute('data-shelf-id');
        var shelf = shelfId ? doc.getElementById(shelfId) : null;
        if (shelf) shelf.hidden = !shelf.hidden;
    });

    // Day tabs with the keyboard: arrows, Home and End
    doc.addEventListener('keydown', function (event) {
        var target = event.target;
        var tab = target && target.closest ? target.closest('[data-tab]') : null;
        if (!tab) return;
        var tabs = $all('[data-tab]');
        var index = tabs.indexOf(tab);
        if (event.key === 'ArrowRight') index += 1;
        else if (event.key === 'ArrowLeft') index -= 1;
        else if (event.key === 'Home') index = 0;
        else if (event.key === 'End') index = tabs.length - 1;
        else return;
        event.preventDefault();
        index = (index + tabs.length) % tabs.length;
        activateTab(tabs[index].getAttribute('data-tab'));
        tabs[index].focus();
    });

    doc.addEventListener('input', function (event) {
        var target = event.target;
        if (target && target.hasAttribute && target.hasAttribute('data-filter')) filterTable(target);
    });

    doc.addEventListener('change', function (event) {
        var target = event.target;
        // Choosing a file to import sends it right away
        if (target && target.hasAttribute && target.hasAttribute('data-auto-submit') && target.form) {
            target.form.submit();
        }
    });

    // The closing time is entered in UTC: show what that is in the admin's own time
    function initClosingTime() {
        var input = doc.getElementById('set-closes-at');
        var label = doc.getElementById('closes-local');
        if (!input || !label) return;
        function show() {
            label.textContent = '';
            if (!input.value) return;
            var utc = new Date(input.value.slice(0, 16) + ':00Z');
            if (isNaN(utc.getTime())) return;
            try {
                label.textContent = 'That is ' + utc.toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' }) + ' in your own time zone.';
            } catch (error) {
                label.textContent = '';
            }
        }
        input.addEventListener('input', show);
        show();
    }

    // Two ways of closing: show only the field that belongs to the chosen one
    function initCloseMode() {
        var select = doc.getElementById('set-close-mode');
        if (!select) return;
        function show() {
            $all('[data-close-mode]').forEach(function (field) {
                field.hidden = field.getAttribute('data-close-mode') !== select.value;
            });
            var label = doc.getElementById('closes-local');
            if (label) label.hidden = select.value === 'day';
        }
        select.addEventListener('change', show);
        show();
    }

    doc.documentElement.classList.add('js');
    activateTab(recall(TAB_KEY));
    initClosingTime();
    initCloseMode();

    // For the automated checks only
    window.kvkAdminTest = { selectSlot: selectSlot, sortTable: sortTable, filterTable: filterTable, activateTab: activateTab };
})();
