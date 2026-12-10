// queue.presentation overlay; walk and delivery are in seconds.

export function createStormCourier() {
  let active = false;
  let walk = 0;
  let delivery = null;

  const overlay = document.createElement('div');
  overlay.id = 'uav-courier-overlay';
  overlay.hidden = true;
  overlay.setAttribute('aria-hidden', 'true');

  const sprite = document.createElement('div');
  sprite.className = 'uav-courier-sprite';
  sprite.style.backgroundImage = 'url(/elf-courier.webp)';

  const parcel = document.createElement('div');
  parcel.className = 'uav-courier-parcel';
  parcel.hidden = true;

  overlay.append(sprite, parcel);

  function draw() {
    const show = active || delivery !== null;
    overlay.hidden = !show;
    parcel.hidden = delivery === null;

    const scale = Math.min(0.9, Math.max(0.48, innerWidth / 900));
    sprite.style.scale = scale;
    parcel.style.scale = scale;
    const x = innerWidth * (0.55 + 0.17 * Math.sin(walk * 0.45));
    const y = Math.min(innerHeight * 0.7, innerHeight - 100);
    overlay.style.translate = `${x}px ${y}px`;

    sprite.style.backgroundPosition = `${-104 * (Math.floor(walk * 8) % 8)}px 0`;

    if (delivery !== null) {
      const t = Math.min(1, delivery / 0.7);
      const ease = t * t * (3 - 2 * t);
      parcel.style.translate = `${16 * scale}px ${-90 * scale * (1 - ease)}px`;
    }
  }

  return {
    mount() {
      document.body.append(overlay);
      draw();
    },
    update(dt) {
      if (!active && delivery === null) return;
      if (delivery !== null) {
        delivery += dt;
        if (delivery >= 0.9) delivery = null;
      } else {
        walk += dt;
      }
      draw();
    },
    setActive(value) {
      active = value;
      draw();
    },
    deliver() {
      if (delivery !== null) return;
      delivery = 0;
      draw();
    },
    stopDelivery() {
      delivery = null;
      draw();
    },
    resize() {
      draw();
    },
    destroy() {
      overlay.remove();
    },
  };
}
