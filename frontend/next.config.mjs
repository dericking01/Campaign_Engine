/** @type {import('next').NextConfig} */
const nextConfig = {
  // Standalone output keeps the production Docker image lean - only the
  // traced node_modules subset needed at runtime is copied in, not the
  // full dependency tree used at build time.
  output: 'standalone',
  reactStrictMode: true,
  // Phase 2 advisory mitigation: Next 14.x's Image Optimization API has
  // unpatched critical advisories (fixed only in 15.5+). The portal's images
  // are small local assets, so they are served as-is and the optimizer
  // endpoint (/_next/image) is also refused at nginx.
  images: { unoptimized: true },
};

export default nextConfig;
