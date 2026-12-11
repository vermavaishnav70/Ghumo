/**
 * 2D Pan/Zoom camera for the Wanderlust Itinerary Moodboard.
 * Writes `translate3d(x, y, 0) scale(z)` directly to the world element via rAF
 * with delta-time normalized exponential easing (smooth on 60Hz & 120Hz displays).
 */

const clamp = (val, min, max) => Math.max(min, Math.min(max, val));

const INTERACTIVE_SELECTOR = [
  "[data-board-card]",
  "[data-board-ui]",
  "[data-board-interactive]",
  ".pl-ask",
  "button",
  "input",
  "textarea",
  "select",
  "a",
  '[draggable="true"]',
].join(", ");

export class Camera {
  constructor(viewportEl, worldEl, options = {}) {
    this.viewport = viewportEl;
    this.world = worldEl;
    this.minZoom = options.minZoom ?? 0.28;
    this.maxZoom = options.maxZoom ?? 2.2;
    this.onZoomChange = typeof options.onZoomChange === "function" ? options.onZoomChange : null;

    this.x = 0;
    this.y = 0;
    this.z = 1;

    this.tx = 0;
    this.ty = 0;
    this.tz = 1;

    this._lastReportedZoom = -1;
    this._raf = 0;
    this._lastTime = 0;
    this._panning = false;
    this._panPointerId = null;
    this._panStartX = 0;
    this._panStartY = 0;
    this._panOriginTx = 0;
    this._panOriginTy = 0;
    this._spaceDown = false;
    this._lastBounds = null;
    this._destroyed = false;

    this._onWheel = this._onWheel.bind(this);
    this._onPointerDown = this._onPointerDown.bind(this);
    this._onPointerMove = this._onPointerMove.bind(this);
    this._onPointerUp = this._onPointerUp.bind(this);
    this._onKeyDown = this._onKeyDown.bind(this);
    this._onKeyUp = this._onKeyUp.bind(this);
    this._tick = this._tick.bind(this);

    if (this.viewport) {
      this.viewport.addEventListener("wheel", this._onWheel, { passive: false });
      this.viewport.addEventListener("pointerdown", this._onPointerDown);
      window.addEventListener("pointermove", this._onPointerMove);
      window.addEventListener("pointerup", this._onPointerUp);
      window.addEventListener("pointercancel", this._onPointerUp);
      window.addEventListener("keydown", this._onKeyDown);
      window.addEventListener("keyup", this._onKeyUp);
    }

    this._applyTransform();
    this._emitZoom();
  }

  _schedule() {
    if (this._destroyed || this._raf) return;
    this._lastTime = performance.now();
    this._raf = requestAnimationFrame(this._tick);
  }

  _tick(now) {
    this._raf = 0;
    if (this._destroyed) return;

    const dt = clamp((now - this._lastTime) / 1000, 0.001, 0.05);
    this._lastTime = now;

    // Delta-time normalized exponential smoothing (consistent feel at 60Hz & 120Hz)
    const speed = this._panning ? 36 : 18;
    const alpha = 1 - Math.exp(-speed * dt);

    this.x += (this.tx - this.x) * alpha;
    this.y += (this.ty - this.y) * alpha;
    this.z += (this.tz - this.z) * alpha;

    const settled =
      Math.abs(this.tx - this.x) < 0.08 &&
      Math.abs(this.ty - this.y) < 0.08 &&
      Math.abs(this.tz - this.z) < 0.0005;

    if (settled) {
      this.x = this.tx;
      this.y = this.ty;
      this.z = this.tz;
    }

    this._applyTransform();

    if (!settled) {
      this._raf = requestAnimationFrame(this._tick);
    }
  }

  _applyTransform() {
    if (this.world) {
      this.world.style.transform = `translate3d(${this.x.toFixed(2)}px, ${this.y.toFixed(2)}px, 0) scale(${this.z.toFixed(4)})`;
    }
    if (this.viewport) {
      this.viewport.style.setProperty("--cam-x", `${this.x.toFixed(2)}px`);
      this.viewport.style.setProperty("--cam-y", `${this.y.toFixed(2)}px`);
      this.viewport.style.setProperty("--cam-z", this.z.toFixed(4));
    }
  }

  _emitZoom() {
    if (!this.onZoomChange) return;
    const rounded = Math.round(this.tz * 100);
    if (rounded !== this._lastReportedZoom) {
      this._lastReportedZoom = rounded;
      this.onZoomChange(this.tz);
    }
  }

  _isInsideOverlayUI(target) {
    if (!target || typeof target.closest !== "function") return false;
    return Boolean(target.closest("[data-board-ui], .pl-ask"));
  }

  _onWheel(event) {
    if (this._destroyed || !this.viewport) return;
    if (this._isInsideOverlayUI(event.target)) return;

    event.preventDefault();

    const isZoomIntent = event.ctrlKey || event.metaKey;
    if (isZoomIntent) {
      const rect = this.viewport.getBoundingClientRect();
      const pointerX = event.clientX - rect.left;
      const pointerY = event.clientY - rect.top;
      const sensitivity = event.ctrlKey ? 0.01 : 0.0028;
      const delta = clamp(event.deltaY, -180, 180);
      const factor = Math.exp(-delta * sensitivity);
      this._zoomAtLocal(factor, pointerX, pointerY);
    } else {
      let dx = event.deltaX;
      let dy = event.deltaY;
      // Normalize line-mode wheel events
      if (event.deltaMode === 1) {
        dx *= 24;
        dy *= 24;
      } else if (event.deltaMode === 2) {
        dx *= 240;
        dy *= 240;
      }
      if (event.shiftKey && dx === 0) {
        dx = dy;
        dy = 0;
      }
      this.tx -= dx;
      this.ty -= dy;
      this._schedule();
    }
  }

  _onPointerDown(event) {
    if (this._destroyed || !this.viewport) return;
    if (this._isInsideOverlayUI(event.target)) return;

    const isMiddleClick = event.button === 1;
    const isPrimary = event.button === 0;
    if (!isPrimary && !isMiddleClick) return;

    const target = event.target;
    const hitInteractive =
      !isMiddleClick &&
      !this._spaceDown &&
      target &&
      typeof target.closest === "function" &&
      Boolean(target.closest(INTERACTIVE_SELECTOR));

    if (hitInteractive) return;

    this._panning = true;
    this._panPointerId = event.pointerId;
    this._panStartX = event.clientX;
    this._panStartY = event.clientY;
    this._panOriginTx = this.tx;
    this._panOriginTy = this.ty;

    this.viewport.dataset.panning = "true";
    try {
      this.viewport.setPointerCapture(event.pointerId);
    } catch {
      // Ignore synthetic events without active pointer capture
    }
    event.preventDefault();
  }

  _onPointerMove(event) {
    if (!this._panning || event.pointerId !== this._panPointerId) return;
    const dx = event.clientX - this._panStartX;
    const dy = event.clientY - this._panStartY;
    this.tx = this._panOriginTx + dx;
    this.ty = this._panOriginTy + dy;
    this._schedule();
  }

  _onPointerUp(event) {
    if (!this._panning || (event.pointerId != null && event.pointerId !== this._panPointerId)) {
      return;
    }
    this._panning = false;
    if (this.viewport) {
      delete this.viewport.dataset.panning;
      try {
        if (this._panPointerId != null) {
          this.viewport.releasePointerCapture(this._panPointerId);
        }
      } catch {
        // Ignore
      }
    }
    this._panPointerId = null;
  }

  _onKeyDown(event) {
    if (event.code === "Space" && !this._isTypingTarget(event.target)) {
      this._spaceDown = true;
      if (this.viewport) {
        this.viewport.dataset.spacePan = "true";
      }
    }
  }

  _onKeyUp(event) {
    if (event.code === "Space") {
      this._spaceDown = false;
      if (this.viewport) {
        delete this.viewport.dataset.spacePan;
      }
    }
  }

  _isTypingTarget(target) {
    if (!target) return false;
    const tag = target.tagName;
    return tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || target.isContentEditable;
  }

  _zoomAtLocal(factor, localX, localY) {
    const nextZ = clamp(this.tz * factor, this.minZoom, this.maxZoom);
    if (Math.abs(nextZ - this.tz) < 0.0001) return;

    const worldX = (localX - this.tx) / this.tz;
    const worldY = (localY - this.ty) / this.tz;

    this.tz = nextZ;
    this.tx = localX - worldX * nextZ;
    this.ty = localY - worldY * nextZ;

    this._emitZoom();
    this._schedule();
  }

  zoomBy(factor, clientX, clientY) {
    if (!this.viewport) return;
    const rect = this.viewport.getBoundingClientRect();
    const localX = typeof clientX === "number" ? clientX - rect.left : rect.width / 2;
    const localY = typeof clientY === "number" ? clientY - rect.top : rect.height / 2;
    this._zoomAtLocal(factor, localX, localY);
  }

  setZoom(zoom) {
    if (!this.viewport) return;
    const clamped = clamp(zoom, this.minZoom, this.maxZoom);
    this.zoomBy(clamped / this.tz);
  }

  fit(bounds, padding = 72, immediate = false) {
    if (!this.viewport || !bounds) return;
    this._lastBounds = bounds;

    const rect = this.viewport.getBoundingClientRect();
    const vw = rect.width || window.innerWidth;
    const vh = rect.height || window.innerHeight - 64;

    const padX = typeof padding === "number" ? padding : padding.x ?? 72;
    const padTop = typeof padding === "number" ? padding : padding.top ?? 88;
    const padBottom = typeof padding === "number" ? padding : padding.bottom ?? 124;

    const availW = Math.max(240, vw - padX * 2);
    const availH = Math.max(200, vh - padTop - padBottom);

    const bw = Math.max(1, bounds.width || 1);
    const bh = Math.max(1, bounds.height || 1);

    const targetZ = clamp(Math.min(availW / bw, availH / bh), this.minZoom, 1.0);
    const centerX = bounds.x + bw / 2;
    const centerY = bounds.y + bh / 2;

    this.tz = targetZ;
    this.tx = vw / 2 - centerX * targetZ;
    this.ty = padTop + availH / 2 - centerY * targetZ;

    if (immediate) {
      this.x = this.tx;
      this.y = this.ty;
      this.z = this.tz;
      this._applyTransform();
    } else {
      this._schedule();
    }
    this._emitZoom();
  }

  reset() {
    if (!this.viewport) return;
    if (this._lastBounds) {
      const rect = this.viewport.getBoundingClientRect();
      const vw = rect.width || window.innerWidth;
      this.tz = 1;
      const bw = this._lastBounds.width || 0;
      this.tx = Math.max(48, (vw - bw) / 2) - (this._lastBounds.x || 0);
      this.ty = 84 - (this._lastBounds.y || 0);
    } else {
      this.tx = 48;
      this.ty = 84;
      this.tz = 1;
    }
    this._emitZoom();
    this._schedule();
  }

  getZoom() {
    return this.tz;
  }

  destroy() {
    this._destroyed = true;
    if (this._raf) {
      cancelAnimationFrame(this._raf);
      this._raf = 0;
    }
    if (this.viewport) {
      this.viewport.removeEventListener("wheel", this._onWheel);
      this.viewport.removeEventListener("pointerdown", this._onPointerDown);
      delete this.viewport.dataset.panning;
      delete this.viewport.dataset.spacePan;
    }
    window.removeEventListener("pointermove", this._onPointerMove);
    window.removeEventListener("pointerup", this._onPointerUp);
    window.removeEventListener("pointercancel", this._onPointerUp);
    window.removeEventListener("keydown", this._onKeyDown);
    window.removeEventListener("keyup", this._onKeyUp);
  }
}

export default Camera;
