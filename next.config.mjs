import { PHASE_DEVELOPMENT_SERVER, PHASE_PRODUCTION_BUILD } from 'next/constants.js';
import prepareProctorAssets from './scripts/prepare-proctor-assets.cjs';

/** @type {(phase: string) => import('next').NextConfig} */
const nextConfig = (phase) => {
  if (phase === PHASE_DEVELOPMENT_SERVER || phase === PHASE_PRODUCTION_BUILD) prepareProctorAssets();
  return {
    devIndicators: false,
    async headers() {
      return [{ source: '/proctor-v1/runtime/:file', headers: [
        { key: 'Cache-Control', value: 'private, max-age=86400' },
      ] }];
    },
    // A production build must not replace bundles used by a running dev server.
    distDir: process.env.AI_PROCTO_DIST_DIR || (phase === PHASE_DEVELOPMENT_SERVER ? '.next-dev' : '.next'),
  };
};

export default nextConfig;
