/* SaveZone - playback-speed steps for the mini player.
 *
 * One list of speeds for the +/- buttons and a reset to 1x. A speed set from
 * YouTube's own menu can sit between two steps; next() snaps to the nearest
 * step first, so the two controls never disagree about what one press means.
 */
(function (root) {
  'use strict';

  const OPTIONS = [0.25, 0.5, 0.75, 1, 1.25, 1.5, 1.75, 2, 2.25, 2.5, 2.75, 3];

  function nearestIndex(rate) {
    let index = 0;
    let best = Infinity;
    OPTIONS.forEach((option, i) => {
      const distance = Math.abs(option - rate);
      if (distance < best) {
        best = distance;
        index = i;
      }
    });
    return index;
  }

  function next(current, delta) {
    const rate = Number(current);
    const direction = Number(delta) < 0 ? -1 : 1;
    const index = Number.isFinite(rate) ? nearestIndex(rate) : OPTIONS.indexOf(1);
    const target = Math.min(OPTIONS.length - 1, Math.max(0, index + direction));
    return OPTIONS[target];
  }

  function reset() {
    return 1;
  }

  root.SaveZoneSpeed = { options: OPTIONS.slice(), next, reset };
})(typeof globalThis !== 'undefined' ? globalThis : this);
