/*
 * Rounded displacement map and pointer sheen adapted from Liquid Glass
 * Components v2.1.0, MIT, by Jaume Cortés Monzón.
 * https://github.com/jcm-developer/liquid-glass-components/blob/344ff65d2302b4282f1981aadd78e494a59bee92/skills/liquid-glass/snippets/liquid-glass.js
 * See ../LIQUID-GLASS-LICENSE.txt.
 */
"use strict";

(() => {
  const reducedMotion = matchMedia("(prefers-reduced-motion: reduce)");
  const solidGlass = [
    matchMedia("(prefers-reduced-transparency: reduce)"),
    matchMedia("(prefers-contrast: more)"),
    matchMedia("(forced-colors: active)"),
  ];
  const coarsePointer = matchMedia("(pointer: coarse)");
  const chromium = navigator.userAgentData?.brands.some(({ brand }) => brand === "Chromium");
  const surfaces = [...document.querySelectorAll("[data-refract]")];

  // Red and green encode the inward offset along the normal of the rounded rim.
  function displacementMap(width, height, radius, bezel) {
    const canvas = document.createElement("canvas");
    canvas.width = width;
    canvas.height = height;
    const context = canvas.getContext("2d");
    const image = context.createImageData(width, height);
    for (let y = 0; y < height; y++) {
      for (let x = 0; x < width; x++) {
        const px = x + .5 - width / 2;
        const py = y + .5 - height / 2;
        const qx = Math.abs(px) - (width / 2 - radius);
        const qy = Math.abs(py) - (height / 2 - radius);
        const corner = qx > 0 && qy > 0 ? Math.hypot(qx, qy) : 0;
        const distance = radius - (corner || Math.max(qx, qy));
        const strength = distance > 0 && distance < bezel ? (1 - distance / bezel) ** 2 : 0;
        const normalX = corner ? qx / corner : Number(qx > qy);
        const normalY = corner ? qy / corner : Number(qy >= qx);
        const offset = (y * width + x) * 4;
        image.data[offset] = 128 - Math.sign(px) * normalX * strength * 127;
        image.data[offset + 1] = 128 - Math.sign(py) * normalY * strength * 127;
        image.data[offset + 2] = 128;
        image.data[offset + 3] = 255;
      }
    }
    context.putImageData(image, 0, 0);
    return canvas.toDataURL();
  }

  if (chromium && CSS.supports("backdrop-filter", "url(#glass-lens)")) {
    const createSVG = (name, attributes) => {
      const node = document.createElementNS("http://www.w3.org/2000/svg", name);
      for (const [key, value] of Object.entries(attributes)) node.setAttribute(key, value);
      return node;
    };
    const svg = createSVG("svg", { width: 0, height: 0, "aria-hidden": "true", class: "glass-defs" });
    const defs = createSVG("defs", {});
    svg.append(defs);
    document.body.append(svg);

    const filters = new Map(surfaces.map((surface, index) => {
      const id = `glass-lens-${index}`;
      const filter = createSVG("filter", {
        id, x: 0, y: 0, filterUnits: "userSpaceOnUse", "color-interpolation-filters": "sRGB",
      });
      const map = createSVG("feImage", { x: 0, y: 0, preserveAspectRatio: "none", result: "map" });
      filter.append(map,
        createSVG("feGaussianBlur", { in: "SourceGraphic", stdDeviation: 3.5, edgeMode: "duplicate", result: "frost" }),
        createSVG("feDisplacementMap", {
          in: "frost", in2: "map", scale: 42, xChannelSelector: "R", yChannelSelector: "G",
        }),
      );
      defs.append(filter);
      return [surface, { filter, map, id, size: "" }];
    }));

    function update(surface) {
      const { offsetWidth: width, offsetHeight: height } = surface;
      if (coarsePointer.matches || solidGlass.some((query) => query.matches)) {
        surface.style.removeProperty("--glass-lens");
        return;
      }
      if (!width || !height) return;
      const lens = filters.get(surface);
      const size = `${width}x${height}`;
      if (size !== lens.size) {
        const radius = Math.min(parseFloat(getComputedStyle(surface).borderTopLeftRadius) || 0, width / 2, height / 2);
        lens.map.setAttribute("href", displacementMap(width, height, radius, Math.min(22, height / 2)));
        for (const node of [lens.filter, lens.map]) {
          node.setAttribute("width", width);
          node.setAttribute("height", height);
        }
        lens.size = size;
      }
      surface.style.setProperty("--glass-lens", `url(#${lens.id}) saturate(150%)`);
    }

    const observer = new ResizeObserver((entries) => {
      for (const { target } of entries) update(target);
    });
    for (const surface of surfaces) observer.observe(surface);
    for (const query of [coarsePointer, ...solidGlass]) {
      query.addEventListener("change", () => surfaces.forEach(update));
    }
  }

  function reflect(event) {
    if (reducedMotion.matches || !(event.target instanceof Element)) return;
    const surface = event.target.closest(".glass-sheen");
    if (!surface) return;
    const rect = surface.getBoundingClientRect();
    surface.style.setProperty("--glass-mx", `${event.clientX - rect.left}px`);
    surface.style.setProperty("--glass-my", `${event.clientY - rect.top}px`);
  }

  document.addEventListener("pointermove", reflect, { passive: true });
  document.addEventListener("pointerdown", reflect, { passive: true });
})();
