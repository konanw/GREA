// Creator's director advances scheduled updates and callbacks between component phases.
define("grea/creator38/scheduler", function(require, module) {
    module.exports = function(cc) {
        var forever = 1.7976931348623157e308, nextId = 0;
        if (!cc.macro) cc.macro = {};
        if (cc.macro.REPEAT_FOREVER === undefined) cc.macro.REPEAT_FOREVER = forever;

        function Scheduler() {
            this.timeScale = 1;
            this.negative = [];
            this.zero = [];
            this.positive = [];
            this.updates = Object.create(null);
            this.timers = Object.create(null);
            this.timerTargets = [];
            this.locked = false;
            this.current = null;
            this.salvaged = false;
        }
        function key(target) { return target && (target.uuid || target.id); }
        function remove(array, entry) {
            var index = array.indexOf(entry);
            if (index >= 0) array.splice(index, 1);
        }
        Scheduler.enableForTarget = function(target) {
            if (!key(target) && !target.__instanceId) target.id = 'Scheduler.' + (++nextId);
        };
        var p = Scheduler.prototype;
        p.setTimeScale = function(value) { this.timeScale = value; };
        p.getTimeScale = function() { return this.timeScale; };
        p.scheduleUpdate = function(target, priority, paused) {
            var id = key(target);
            if (!id) return;
            var entry = this.updates[id];
            if (entry) {
                if (entry.priority === priority || this.locked) {
                    entry.deleted = false;
                    entry.paused = paused;
                    return;
                }
                this.unscheduleUpdate(target);
            }
            var list = priority === 0 ? this.zero : priority < 0 ? this.negative : this.positive;
            entry = { target: target, priority: priority, paused: paused, deleted: false, list: list };
            var index = 0;
            while (index < list.length && list[index].priority <= priority) index++;
            list.splice(index, 0, entry);
            this.updates[id] = entry;
        };
        p.unscheduleUpdate = function(target) {
            var id = key(target), entry = id && this.updates[id];
            if (!entry) return;
            if (this.locked) entry.deleted = true;
            else { remove(entry.list, entry); delete this.updates[id]; }
        };
        p.schedule = function(callback, target, interval, repeat, delay, paused) {
            if (typeof callback !== 'function') { var swap = callback; callback = target; target = swap; }
            if (arguments.length >= 3 && arguments.length <= 5) {
                paused = !!repeat; repeat = cc.macro.REPEAT_FOREVER; delay = 0;
            }
            var id = key(target);
            if (!id) return;
            var group = this.timers[id];
            if (!group) {
                group = { target: target, paused: paused, timers: [], index: 0 };
                this.timers[id] = group;
                this.timerTargets.push(group);
            }
            for (var i = 0; i < group.timers.length; i++) {
                if (group.timers[i].callback === callback) { group.timers[i].interval = interval; return; }
            }
            group.timers.push({ callback: callback, target: target, interval: interval, repeat: repeat,
                delay: delay, useDelay: delay > 0, forever: repeat === cc.macro.REPEAT_FOREVER,
                elapsed: -1, times: 0 });
            if (this.current === group && this.salvaged) this.salvaged = false;
        };
        p.removeGroup = function(group) {
            delete this.timers[key(group.target)];
            remove(this.timerTargets, group);
        };
        p.unschedule = function(callback, target) {
            var id = key(target), group = id && this.timers[id];
            if (!callback || !group) return;
            for (var i = 0; i < group.timers.length; i++) {
                if (group.timers[i].callback === callback) {
                    group.timers.splice(i, 1);
                    if (group.index >= i) group.index--;
                    if (!group.timers.length) {
                        if (this.current === group) this.salvaged = true;
                        else this.removeGroup(group);
                    }
                    return;
                }
            }
        };
        p.unscheduleAllForTarget = function(target) {
            var id = key(target), group = id && this.timers[id];
            if (group) {
                group.timers.length = 0;
                if (this.current === group) this.salvaged = true;
                else this.removeGroup(group);
            }
            this.unscheduleUpdate(target);
        };
        p.isScheduled = function(callback, target) {
            var id = key(target), group = id && this.timers[id];
            if (!group) return false;
            for (var i = 0; i < group.timers.length; i++) if (group.timers[i].callback === callback) return true;
            return false;
        };
        p.pauseTarget = function(target) { this.setPaused(target, true); };
        p.resumeTarget = function(target) { this.setPaused(target, false); };
        p.setPaused = function(target, paused) {
            var id = key(target), group = id && this.timers[id], entry = id && this.updates[id];
            if (group) group.paused = paused;
            if (entry) entry.paused = paused;
        };
        p.isTargetPaused = function(target) {
            var id = key(target), group = id && this.timers[id], entry = id && this.updates[id];
            return group ? !!group.paused : entry ? !!entry.paused : false;
        };
        p.update = function(dt) {
            this.locked = true;
            dt *= this.timeScale;
            var lists = [this.negative, this.zero, this.positive], list, entry, i, j, length;
            for (j = 0; j < lists.length; j++) {
                list = lists[j]; length = list.length;
                for (i = 0; i < length; i++) {
                    entry = list[i];
                    if (!entry.paused && !entry.deleted) entry.target.update(dt);
                }
            }
            for (i = 0; i < this.timerTargets.length; i++) {
                var group = this.timerTargets[i];
                this.current = group; this.salvaged = false;
                if (!group.paused) {
                    for (group.index = 0; group.index < group.timers.length; group.index++) {
                        var timer = group.timers[group.index];
                        if (timer.elapsed === -1) { timer.elapsed = 0; timer.times = 0; }
                        else {
                            timer.elapsed += dt;
                            if (timer.forever && !timer.useDelay) {
                                if (timer.elapsed >= timer.interval) {
                                    timer.callback.call(timer.target, timer.elapsed); timer.elapsed = 0;
                                }
                            } else {
                                if (timer.useDelay) {
                                    if (timer.elapsed >= timer.delay) {
                                        timer.callback.call(timer.target, timer.elapsed);
                                        timer.elapsed -= timer.delay; timer.times++; timer.useDelay = false;
                                    }
                                } else if (timer.elapsed >= timer.interval) {
                                    timer.callback.call(timer.target, timer.elapsed); timer.elapsed = 0; timer.times++;
                                }
                                if (!timer.forever && timer.times > timer.repeat) this.unschedule(timer.callback, timer.target);
                            }
                        }
                    }
                }
                if (this.salvaged && !group.timers.length) { this.removeGroup(group); i--; }
            }
            for (j = 0; j < lists.length; j++) {
                list = lists[j];
                for (i = 0; i < list.length;) {
                    entry = list[i];
                    if (entry.deleted) { list.splice(i, 1); delete this.updates[key(entry.target)]; }
                    else i++;
                }
            }
            this.locked = false; this.current = null;
        };
        var scheduler = new Scheduler();
        cc.Scheduler = Scheduler;
        cc.Director.instance = cc.director;
        cc.director.getScheduler = function() { return scheduler; };
        cc.director.setScheduler = function(value) { scheduler = value; };
    };
});
require("grea/creator38/scheduler");
