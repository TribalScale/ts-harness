import * as stylex from "@stylexjs/stylex";
import type { ReactNode } from "react";
import { Card } from "@astryxdesign/core/Card";
import { Center } from "@astryxdesign/core/Center";
import { Heading } from "@astryxdesign/core/Heading";
import { Text } from "@astryxdesign/core/Text";
import { VStack } from "@astryxdesign/core/VStack";
import { colorVars } from "@astryxdesign/core/theme/tokens.stylex";
import { BrandMark } from "../layout/BrandMark";

export const SIGN_IN_TAGLINE = "Sign in to follow and approve your team's work";
export const SIGN_IN_FOOTER = "Access is managed by your organization's sign-in.";

const styles = stylex.create({
  // The page paints its own background: there is no app shell around it.
  page: { minHeight: "100dvh", backgroundColor: colorVars["--color-background-body"] },
  // About 400px wide, shrinking with the screen (16px gutters on a phone come from the page padding).
  column: { width: "100%", maxWidth: "25rem" },
  centered: { textAlign: "center" },
});

/**
 * The frame of the signed-out screens (sign-in, connecting, API unreachable): a card centred on
 * the page with the TS mark, the product name and a one-line description, then the screen's own
 * content, and a short neutral line under the card.
 */
export function AuthLayout({ children }: { children: ReactNode }) {
  return (
    <Center role="main" axis="both" paddingInline={4} paddingBlock={6} xstyle={styles.page}>
      <VStack gap={4} hAlign="stretch" xstyle={styles.column}>
        <Card padding={6} width="100%" elevation="low">
          <VStack gap={6} hAlign="stretch">
            <VStack gap={3} hAlign="center">
              <BrandMark />
              <VStack gap={1} hAlign="center">
                <Heading level={1}>TS Harness</Heading>
                <Text type="supporting" color="secondary" xstyle={styles.centered}>
                  {SIGN_IN_TAGLINE}
                </Text>
              </VStack>
            </VStack>
            {children}
          </VStack>
        </Card>
        <Text type="supporting" color="secondary" size="sm" xstyle={styles.centered}>
          {SIGN_IN_FOOTER}
        </Text>
      </VStack>
    </Center>
  );
}
