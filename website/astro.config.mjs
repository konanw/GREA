// The pages, the menu and the address come from .generated/site.json, which scripts/build_site.py writes from pages.json.
import { defineConfig } from 'astro/config';
import starlight from '@astrojs/starlight';
import { readFileSync } from 'node:fs';

const site = JSON.parse(readFileSync(new URL('./.generated/site.json', import.meta.url), 'utf8'));

export default defineConfig({
  site: site.origin,
  base: site.base,
  srcDir: './.generated/src',
  publicDir: './.generated/public',
  trailingSlash: 'always',
  integrations: [
    {
      name: 'grea-diagrams',
      hooks: { 'astro:config:setup': ({ injectScript }) => injectScript('page', "import '/.generated/src/scripts/diagrams.js';") },
    },
    starlight({
      title: 'GREA',
      logo: { light: './.generated/src/assets/logo_light.svg', dark: './.generated/src/assets/logo_dark.svg', alt: 'GREA' },
      favicon: '/favicon.svg',
      defaultLocale: 'root',
      locales: { root: { label: '简体中文', lang: 'zh-CN' }, en: { label: 'English', lang: 'en' } },
      social: [{ icon: 'github', label: 'GitHub', href: site.repository }],
      sidebar: site.sidebar,
      customCss: ['./.generated/src/styles/site.css'],
      expressiveCode: { defaultProps: { wrap: true } },
      credits: false,
    }),
  ],
});
