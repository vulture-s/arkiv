<!-- Inline monospace text. dim = quiet color. -->
<script>
  export let dim = false
  export let style = ''
  // Forwarded so a caller can explain a compact readout without wrapping this in
  // another element. Svelte drops attributes a component does not declare, and it
  // drops them silently — `title=` on <Mono> looked right in the source and simply
  // never reached the DOM.
  export let title = undefined
  // Same trap, `class=`: the offload page's red "do not format this card" line was
  // plain white for months because its class never got here.
  let klass = ''
  export { klass as class }
</script>

<span class="ak-mono {klass}" class:dim {style} {title}><slot /></span>

<style>
  .dim {
    color: var(--quiet);
  }
</style>
