// @nuxt/eslint ships a ready-made flat config; keep the generated one thin.
import withNuxt from './.nuxt/eslint.config.mjs'

export default withNuxt({
  rules: {
    'vue/multi-word-component-names': 'off',
  },
})
