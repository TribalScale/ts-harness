/**
 * The "TS" logo mark: the sidebar and top bar show it beside the product name, and the sign-in
 * page above it. Styled by `.brand-mark` in styles.css (the AppShell layout rules). Decorative:
 * the product name next to it is the text.
 */
export function BrandMark() {
  return (
    <span className="brand-mark" aria-hidden="true">
      TS
    </span>
  );
}
