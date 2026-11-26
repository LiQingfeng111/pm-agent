import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

// 前端跑在 5173，接口全部代理到本地 FastAPI(8765)，
// 这样开发时前端代码里写相对路径 /api 即可，不用处理跨域。
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      '/api': {
        target: 'http://127.0.0.1:8765',
        changeOrigin: true,
        // SSE 必须关闭缓冲，否则事件会被攒着不下发
        configure: (proxy) => {
          proxy.on('proxyRes', (proxyRes) => {
            if (proxyRes.headers['content-type']?.includes('text/event-stream')) {
              proxyRes.headers['cache-control'] = 'no-cache, no-transform';
            }
          });
        },
      },
    },
  },
  build: {
    outDir: '../web',
    emptyOutDir: true,
  },
});
