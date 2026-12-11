/**
 * Tailwind CSS configuration for the compiled production stylesheet.
 *
 * The content globs deliberately include every surface that can carry a class
 * name, not only the templates:
 * - templates: server-rendered markup, including inline `classList` calls;
 * - static: the vendored and local helper scripts;
 * - apps/core/config: Python modules hold literal class strings for widgets,
 *   form styles and the company logo shape classes.
 *
 * A class that is built at runtime from a non-literal expression cannot be
 * found by the extractor. The codebase keeps those class names as literal
 * strings (pinned by the existing UI tests), so the compiled sheet matches the
 * Play CDN output for the screens that exist today.
 *
 * @type {import('tailwindcss').Config}
 */
module.exports = {
  content: [
    "./templates/**/*.html",
    "./static/**/*.js",
    "./apps/**/*.py",
    "./core/**/*.py",
    "./config/**/*.py",
  ],
  theme: {
    extend: {},
  },
  plugins: [],
};
