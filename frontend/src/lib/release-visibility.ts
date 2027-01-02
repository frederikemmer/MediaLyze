// Flip these switches when the unfinished features are ready for a future release.
// Keep the implementation and its existing test coverage intact.
export const releaseVisibility = {
  federation: __APP_VERSION__ === "dev" || /-dev(?:\.)?\d+$/.test(__APP_VERSION__),
  automationRules: true,
};
