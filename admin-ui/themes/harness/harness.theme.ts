// The harness theme. `astryx experimental theme editor` wrote this file once and never changes it again.
// The checked settings live in harness.settings.json and the generated harness.settings.ts;
// change them with `astryx experimental theme editor set harness ...`. Add your own changes below: they win over the settings.
import {defineTheme} from '@astryxdesign/core/theme';
import {harnessSettings} from './harness.settings';

export const harnessTheme = defineTheme({
  extends: harnessSettings,
  name: 'harness',
});
