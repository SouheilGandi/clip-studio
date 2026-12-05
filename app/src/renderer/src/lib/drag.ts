/**
 * Follow the pointer until the button is released: `onMove` runs on every move,
 * `onUp` once on release. Returns a function that stops listening early.
 */
export function followPointer(onMove: (e: PointerEvent) => void, onUp?: (e: PointerEvent) => void): () => void {
  const stop = () => {
    window.removeEventListener('pointermove', onMove)
    window.removeEventListener('pointerup', up)
  }
  const up = (e: PointerEvent) => { stop(); onUp?.(e) }
  window.addEventListener('pointermove', onMove)
  window.addEventListener('pointerup', up)
  return stop
}
