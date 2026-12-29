import type { Register } from 'claude-code'

// Saves two percentages and their reset times where office.py can read them. Nothing else leaves the session.
export const register: Register = on => {
  on('session.measure', async ($, e, next) => {
    const limits = e.rateLimits
      .filter(w => w.kind === 'five_hour' || w.kind === 'seven_day')
      .map(({ kind, percentUsed, resetsAt }) => ({ kind, percentUsed, resetsAt }))
    if (limits.length) {
      const home = (await $.env.get('HOME')) ?? (await $.env.get('USERPROFILE'))
      const base = (await $.env.get('CLAUDE_CONFIG_DIR')) ?? `${home}/.claude`
      await $.fs.write(`${base}/office-limits.json`, JSON.stringify(limits))
    }
    return next(e)
  }).catch(($, e, next) => next(e))
}
