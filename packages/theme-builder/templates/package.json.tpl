{
  "name": "{{THEME_NAME}}",
  "version": "{{THEME_VERSION}}",
  "description": "{{THEME_DESCRIPTION}}",
  "type": "module",
  "scripts": {
    "build": "vite build",
    "dev": "vite build --watch",
    "pack": "theme-builder pack",
    "validate": "theme-builder validate"
  },
  "devDependencies": {
    "@vitejs/plugin-vue": "^5.2.4",
    "vite": "^6.4.6",
    "vue": "^3.5.42",
    "vuetify": "^3.0.0"
  }
}
