import type { Register } from 'claude-code'

const PAGE = 'http://127.0.0.1:4318/'

export const register: Register = on => {
  on('session.start', async ($, e, next) => {
    await $.command.register({ name: 'greed', description: "Link to greed's page" })
    return next(e)
  })

  on('command.run', { command: 'greed' }, () => ({ text: `greed's page: ${PAGE}` }))
}
