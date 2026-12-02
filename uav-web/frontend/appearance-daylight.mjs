const palette = [
  [0, [12, 23, 42], [32, 47, 66]],
  [5, [21, 35, 56], [76, 69, 77]],
  [6.5, [73, 76, 94], [202, 131, 101]],
  [9, [49, 80, 105], [172, 170, 151]],
  [12, [47, 85, 112], [188, 190, 162]],
  [16, [53, 80, 104], [181, 160, 134]],
  [18, [75, 73, 90], [201, 122, 91]],
  [19.5, [25, 35, 57], [92, 69, 78]],
  [24, [12, 23, 42], [32, 47, 66]],
];

export function daylightAt(date) {
  const hour = date.getHours() + date.getMinutes() / 60 + date.getSeconds() / 3600;
  const index = Math.max(1, palette.findIndex(stop => stop[0] >= hour));
  const [start, ...from] = palette[index - 1];
  const [end, ...to] = palette[index];
  const t = (hour - start) / (end - start);
  const color = i => from[i].map((value, channel) => Math.round(value + (to[i][channel] - value) * t));
  const rgb = values => `rgb(${values.join(', ')})`;
  const day = hour >= 6 && hour < 18;
  const phase = ((hour - (day ? 6 : 18) + 24) % 24) / 12;
  const elevation = Math.sin(Math.PI * phase);
  const body = {x: .12 + .76 * phase, y: .43 - .31 * elevation,
    alpha: Math.min(1, phase * 12, (1 - phase) * 12)};
  const sunlight = Math.min(1, Math.max(0, .45 + (day ? elevation : -elevation) * 2));
  const tint = [140, 166, 198].reduce((value, channel, i) => {
    const warm = [255, 190, 147][i] + [0, 62, 88][i] * (day ? elevation : 0);
    return value * 256 + Math.round(channel + (warm - channel) * sunlight);
  }, 0);
  return {
    sky: `linear-gradient(180deg, ${rgb(color(0))} 0%, ${rgb(color(1))} 100%)`,
    sun: day ? body : {...body, alpha: 0},
    moon: day ? {...body, alpha: 0} : body,
    tint,
    shadow: {
      direction: Math.cos(Math.PI * phase),
      length: 1.35 - elevation * .9,
      alpha: Math.min(1, elevation * 4) * (day ? .27 : .16),
    },
  };
}

export function seasonAt(preference, date) {
  const seasons = ['spring', 'summer', 'autumn', 'winter'];
  if (seasons.includes(preference)) return preference;
  return seasons[Math.floor((date.getMonth() + 10) % 12 / 3)];
}
