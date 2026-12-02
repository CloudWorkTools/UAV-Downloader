const palette = [
  [0, [12, 23, 42], [32, 47, 66]],
  [5, [21, 35, 56], [76, 69, 77]],
  [6.5, [73, 76, 94], [202, 131, 101]],
  [9, [103, 151, 171], [194, 192, 172]],
  [12, [112, 165, 188], [211, 211, 190]],
  [16, [92, 142, 164], [199, 182, 154]],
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
  const light = day ? elevation : elevation * .25;
  return {
    sky: `linear-gradient(180deg, ${rgb(color(0))} 0%, ${rgb(color(1))} 100%)`,
    sun: day ? body : {...body, alpha: 0},
    moon: day ? {...body, alpha: 0} : body,
    tint: day ? (elevation < .4 ? 0xffc6a4 : 0xffffff) : 0x8ca8c3,
    shadow: {direction: 1 - 2 * phase, length: 1.2 - elevation * .9, alpha: day ? .22 : .12},
    light,
  };
}
