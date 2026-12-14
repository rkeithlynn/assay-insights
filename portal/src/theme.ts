/**
 * Brand colours (BUILD_SPEC.md section 11), in the navy and gold of the illustrations.
 *
 * The bolder look, first step (owner, 2026-12-07): a deeper navy banner and navigation with a
 * subtle gradient (shell.css), gold on the current navigation item and on primary buttons,
 * and a softly tinted page behind white panels. Every pair of text and background keeps WCAG
 * AA contrast (4.5:1 or more):
 *
 * | Text | Background | Contrast |
 * | --- | --- | --- |
 * | Navy #14213D (primary button) | Gold #F2B632 | 8.8:1 |
 * | Navy #14213D (primary button, hover; pressed) | #E3A41C; #D4980F | 7.3:1; 6.3:1 |
 * | Navigation link #D5DCEA | Navy #0E1A33 to #1A2B50 | 10.1:1 or more |
 * | Current navigation link #FFFFFF | Navy #0E1A33 to #1A2B50 | 13.9:1 or more |
 * | Banner text #FFFFFF | Navy #0B1630 to #1E3260 | 12.5:1 or more |
 * | Body text #000716; secondary #5F6B7A | Page tint #F2F4F9 | 18.3:1; 4.9:1 |
 * | Links and headings, navy #14213D | White panels; page tint | 16.0:1; 14.5:1 |
 * | Welcome heading #FFFFFF (Home's band, home.css; 2026-12-13) | Navy #0B1630 to #1E3260 | 12.5:1 or more |
 *
 * Gold text on white fails AA, so links stay navy; gold appears on white only as a border
 * or a focus ring (#B07D12). Nothing loads from outside the portal.
 */

import { applyTheme } from "@cloudscape-design/components/theming";

export const NAVY = "#14213D";
export const NAVY_DEEP = "#0E1A33";
export const NAVY_HOVER = "#22345C";
export const GOLD = "#F2B632";
export const GOLD_HOVER = "#E3A41C";
export const GOLD_ACTIVE = "#D4980F";
export const GOLD_ON_WHITE = "#B07D12";
export const PAGE_TINT = "#F2F4F9";

export function applyBrand(): void {
  applyTheme({
    theme: {
      tokens: {
        colorBackgroundButtonPrimaryDefault: GOLD,
        colorBackgroundButtonPrimaryHover: GOLD_HOVER,
        colorBackgroundButtonPrimaryActive: GOLD_ACTIVE,
        colorTextButtonPrimaryDefault: NAVY,
        colorTextButtonPrimaryHover: NAVY,
        colorTextButtonPrimaryActive: NAVY,
        colorTextLinkDefault: NAVY,
        colorTextLinkHover: NAVY_HOVER,
        colorTextHeadingDefault: NAVY,
        colorBorderItemFocused: GOLD_ON_WHITE,
        colorBackgroundLayoutMain: PAGE_TINT,
      },
      contexts: {
        "top-navigation": {
          tokens: {
            colorBackgroundContainerContent: NAVY_DEEP,
            colorTextInteractiveHover: GOLD,
          },
        },
      },
    },
  });
}
