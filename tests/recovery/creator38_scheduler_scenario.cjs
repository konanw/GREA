// Shared source-oracle and converted-runtime scenario for the Creator scheduler.
module.exports = function(Scheduler, forever) {
    const trace = [], scheduler = new Scheduler();
    const neg = {id:'negative', update(dt) { trace.push('negative:' + dt); }};
    const zero = {id:'zero', update(dt) { trace.push('zero:' + dt); }};
    const pos = {id:'positive', update(dt) { trace.push('positive:' + dt); }};
    const target = {id:'timer'}, other = {id:'other'}, nested = {id:'nested'};
    function delayed(dt) { trace.push('delayed:' + dt + ':' + this.id); }
    function repeating(dt) { trace.push('repeat:' + dt + ':' + this.id); }
    function second(dt) { trace.push('second:' + dt); }
    function first(dt) {
        trace.push('first:' + dt);
        scheduler.unschedule(first, nested);
        scheduler.schedule(second, nested, 0, 0, 0, false);
    }
    scheduler.scheduleUpdate(pos, 20, false);
    scheduler.scheduleUpdate(neg, -1, false);
    scheduler.scheduleUpdate(zero, 0, false);
    scheduler.schedule(delayed, target, 2, 1, 3, false);
    scheduler.schedule(repeating, other, 2);
    scheduler.schedule(first, nested, 0, forever, 0, false);
    scheduler.update(1); // Newly added timers do not fire in their first frame.
    scheduler.pauseTarget(target);
    trace.push('paused:' + scheduler.isTargetPaused(target));
    scheduler.update(1);
    scheduler.resumeTarget(target);
    trace.push('resumed:' + scheduler.isTargetPaused(target));
    scheduler.update(1);
    scheduler.update(1);
    scheduler.update(1);
    scheduler.update(1);
    scheduler.update(1);
    trace.push('delayedScheduled:' + scheduler.isScheduled(delayed, target));
    scheduler.unschedule(repeating, other);
    scheduler.unscheduleUpdate(neg);
    scheduler.setTimeScale(0.5);
    scheduler.update(2);
    trace.push('repeatScheduled:' + scheduler.isScheduled(repeating, other));
    return trace;
};
