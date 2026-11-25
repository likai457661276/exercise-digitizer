import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

export default defineConfig({
  plugins: [react(), {
    name: 'kityformula-fonts',
    configureServer(server) {
      server.middlewares.use('/resource/kityformula/resource', (request, response, next) => {
        if (request.headers.origin === 'null') {
          response.setHeader('Access-Control-Allow-Origin', 'null')
          response.setHeader('Access-Control-Allow-Methods', 'GET, HEAD, OPTIONS')
          response.setHeader('Access-Control-Allow-Headers', '*')
          if (request.method === 'OPTIONS') {
            response.statusCode = 204
            response.end()
            return
          }
        }
        next()
      })
    },
  }],
  server: {
    host: '127.0.0.1',
    proxy: { '/api': 'http://127.0.0.1:8000' },
  },
})
