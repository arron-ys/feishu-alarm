const tau = 2 * Math.PI;

function glow(ctx, x, y, radius, inner, outer) {
  const gradient = ctx.createRadialGradient(x, y, 0, x, y, radius);
  gradient.addColorStop(0, inner);
  gradient.addColorStop(1, outer);
  ctx.fillStyle = gradient;
  ctx.fillRect(x - radius, y - radius, radius * 2, radius * 2);
}

function ribbon(ctx) {
  glow(ctx, 102, 58, 55, "rgba(95,133,248,.15)", "rgba(95,133,248,0)");
  ctx.save();
  ctx.translate(94, 53);
  ctx.rotate(-.18);
  const light = ctx.createLinearGradient(-77, -8, 71, 15);
  light.addColorStop(0, "#61badf");
  light.addColorStop(.19, "#b0f1ff");
  light.addColorStop(.38, "#6caffb");
  light.addColorStop(.59, "#807ddd");
  light.addColorStop(.85, "#cabdff");
  light.addColorStop(1, "#7788d5");
  ctx.strokeStyle = light;
  for (let layer = 0; layer <= 38; layer++) {
    const depth = layer / 19 - 1;
    ctx.beginPath();
    for (let step = 0; step <= 256; step++) {
      const a = tau * step / 256;
      const x = 64 * Math.cos(a) + depth * (5 + 9 * Math.sin(a));
      const y = 18 * Math.sin(2 * a + .35) + 10 * Math.sin(a)
        + depth * (9 * Math.cos(a - .2) + 2 * Math.cos(2 * a));
      if (step === 0) ctx.moveTo(x, y);
      else ctx.lineTo(x, y);
    }
    ctx.closePath();
    const rim = layer === 0 || layer === 38;
    ctx.globalAlpha = rim ? .86 : .27 + .12 * (1 + Math.cos(depth * Math.PI));
    ctx.lineWidth = rim ? .92 : .46;
    ctx.stroke();
  }
  ctx.restore();
}

for (const canvas of document.querySelectorAll(".header-art")) {
  const ctx = canvas.getContext("2d");
  ctx.scale(canvas.width / 188, canvas.height / 114);
  ribbon(ctx);
}
