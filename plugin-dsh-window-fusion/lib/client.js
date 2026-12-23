/**
 * dsh-window-fusion 的 Client 半：快捷键设置弹层。
 *
 * 窗口切换 UI 已改成 Python 伴生进程画的左边缘图标卡片（layered.paint_dock）。
 * 这里只保留一个静默的 shell.overlay 监听者：边缘卡片里点「快捷键设置」后，
 * 宿主把 settingsAt 放进 /state，页面随即弹出可录制新快捷键的对话框。
 */
window.__ModuleLoader__.load({
  id: 'dsh-window-fusion',
  factory(require) {
    const React = require('react')
    const h = React.createElement
    const NS = 'dsh-window-fusion'
    const DEFAULT_HOTKEY = 'Ctrl+Alt+X'

    const zh = {
      settingsTitle: '快捷键设置',
      settingsDesc: '点击下面的输入框，再按下新的组合键；保存后立即生效并会记住。',
      shortcutLabel: '新快捷键',
      placeholder: '点击这里，然后按下组合键…',
      recorderHint: '按 Esc 取消 · 至少包含 Ctrl / Alt / Shift / Win 之一 · 留空保存可关闭',
      needModifier: '至少需要一个 Ctrl / Alt / Shift / Win 修饰键。',
      unsupportedKey: '这个键不支持，请换一个键。',
      hotkeyRejected: '快捷键无效或已被占用，请换一个组合。',
      saveFailed: '保存失败，请稍后再试。',
      save: '保存',
      saving: '保存中…',
      cancel: '取消',
      resetDefault: '恢复默认',
      clearShortcut: '关闭快捷键',
    }
    const en = {
      settingsTitle: 'Shortcut settings',
      settingsDesc: 'Click the field below and press the new key combination. It takes effect immediately and is remembered.',
      shortcutLabel: 'New shortcut',
      placeholder: 'Click here, then press a combination…',
      recorderHint: 'Esc cancels · include Ctrl / Alt / Shift / Win · save an empty value to turn it off',
      needModifier: 'Include at least one Ctrl / Alt / Shift / Win modifier.',
      unsupportedKey: 'That key is not supported — try another.',
      hotkeyRejected: 'The shortcut is invalid or already in use — try another.',
      saveFailed: 'Could not save — try again.',
      save: 'Save',
      saving: 'Saving…',
      cancel: 'Cancel',
      resetDefault: 'Reset to default',
      clearShortcut: 'Turn off shortcut',
    }

    function format(dict, key, params) {
      let text = dict[key] || key
      if (params) {
        for (const name of Object.keys(params)) {
          text = text.replaceAll('{' + name + '}', String(params[name]))
        }
      }
      return text
    }

    function api(path) {
      const relative = 'dsh-window-fusion/' + path.replace(/^\/+/, '')
      if (typeof document === 'undefined') return '/' + relative
      const url = new URL(relative, document.baseURI)
      return `${url.pathname}${url.search}`
    }

    async function asJson(response) {
      let body = null
      try { body = await response.json() } catch { /* non-JSON */ }
      if (!response.ok || !body || body.ok !== true) {
        throw new Error(body && body.error ? body.error : 'HTTP ' + response.status)
      }
      return body
    }

    function useFusionState() {
      const [data, setData] = React.useState(null)
      const [unavailable, setUnavailable] = React.useState(false)
      const ticket = React.useRef(0)

      const load = React.useCallback(async () => {
        const mine = ++ticket.current
        try {
          const body = await asJson(await fetch(api('state'), { cache: 'no-store' }))
          if (mine === ticket.current) {
            setData(body)
            setUnavailable(false)
          }
          return true
        } catch {
          if (mine === ticket.current) setUnavailable(true)
          return false
        }
      }, [])

      React.useEffect(() => {
        let stopped = false
        let timer = 0
        let misses = 0
        const schedule = (ms) => {
          window.clearTimeout(timer)
          timer = window.setTimeout(run, ms)
        }
        const run = async () => {
          if (stopped || document.visibilityState === 'hidden') return
          const ok = await load()
          if (stopped || document.visibilityState === 'hidden') return
          misses = ok ? 0 : Math.min(misses + 1, 4)
          schedule(misses === 0 ? 900 : 900 * Math.pow(2, misses))
        }
        const onVisibility = () => {
          if (stopped) return
          if (document.visibilityState === 'hidden') window.clearTimeout(timer)
          else schedule(0)
        }
        document.addEventListener('visibilitychange', onVisibility)
        if (document.visibilityState !== 'hidden') schedule(0)
        return () => {
          stopped = true
          window.clearTimeout(timer)
          document.removeEventListener('visibilitychange', onVisibility)
          ticket.current += 1
        }
      }, [load])

      return { data, unavailable, load }
    }

    function keyNameFromEvent(event) {
      const code = event.code || ''
      if (/^Key[A-Z]$/.test(code)) return code.slice(3)
      if (/^Digit[0-9]$/.test(code)) return code.slice(5)
      if (/^F([1-9]|1[0-9]|2[0-4])$/.test(code)) return code
      const punctuation = {
        Backquote: '`', Minus: '-', Equal: '=', BracketLeft: '[', BracketRight: ']',
        Backslash: '\\', Semicolon: ';', Quote: "'", Comma: ',', Period: '.', Slash: '/',
      }
      if (punctuation[code]) return punctuation[code]
      const named = {
        Tab: 'Tab', Enter: 'Enter', Escape: 'Esc', Backspace: 'Backspace', Insert: 'Insert',
        Delete: 'Delete', Home: 'Home', End: 'End', PageUp: 'PageUp', PageDown: 'PageDown',
        ArrowLeft: 'Left', ArrowUp: 'Up', ArrowRight: 'Right', ArrowDown: 'Down',
      }
      if (event.key === ' ') return 'Space'
      return named[event.key] || named[code] || null
    }

    function HotkeySettingsOverlay(props) {
      const { data, load } = useFusionState()
      const [open, setOpen] = React.useState(false)
      const [draft, setDraft] = React.useState('')
      const [error, setError] = React.useState('')
      const [saving, setSaving] = React.useState(false)
      const inputRef = React.useRef(null)
      const seenSettings = React.useRef(0)
      const t = typeof props.t === 'function' ? props.t : (key) => format(zh, key)
      const settingsAt = data ? Number(data.settingsAt) || 0 : 0
      const currentHotkey = data && typeof data.hotkey === 'string' ? data.hotkey : ''

      React.useEffect(() => {
        if (settingsAt > seenSettings.current) {
          seenSettings.current = settingsAt
          if (Math.abs(Date.now() / 1000 - settingsAt) < 10) {
            setDraft(currentHotkey)
            setError('')
            setOpen(true)
          }
        }
      }, [settingsAt, currentHotkey])

      React.useEffect(() => {
        if (!open) return
        const focusTimer = window.setTimeout(() => {
          if (inputRef.current) inputRef.current.focus()
        }, 30)
        const onWindowKey = (event) => {
          if (event.key !== 'Escape') return
          event.preventDefault()
          event.stopPropagation()
          setOpen(false)
        }
        window.addEventListener('keydown', onWindowKey, true)
        return () => {
          window.clearTimeout(focusTimer)
          window.removeEventListener('keydown', onWindowKey, true)
        }
      }, [open])

      const save = async () => {
        if (saving) return
        setSaving(true)
        setError('')
        try {
          await asJson(await fetch(api('hotkey'), {
            method: 'POST',
            headers: { 'content-type': 'application/json' },
            body: JSON.stringify({ hotkey: draft.trim() }),
          }))
          await load()
          setOpen(false)
        } catch (err) {
          setError(err && err.message === 'hotkey_rejected' ? t('hotkeyRejected') : t('saveFailed'))
        } finally {
          setSaving(false)
        }
      }

      const onKeyDown = (event) => {
        if (event.key === 'Escape' && !event.ctrlKey && !event.altKey && !event.shiftKey && !event.metaKey) {
          event.preventDefault()
          setOpen(false)
          return
        }
        if (event.key === 'Control' || event.key === 'Alt' || event.key === 'Shift' || event.key === 'Meta') return
        event.preventDefault()
        event.stopPropagation()
        if (event.repeat || saving) return
        const name = keyNameFromEvent(event)
        if (!name) {
          setError(t('unsupportedKey'))
          return
        }
        const mods = []
        if (event.ctrlKey) mods.push('Ctrl')
        if (event.altKey) mods.push('Alt')
        if (event.shiftKey) mods.push('Shift')
        if (event.metaKey) mods.push('Win')
        if (mods.length === 0) {
          setError(t('needModifier'))
          return
        }
        setDraft(mods.join('+') + '+' + name)
        setError('')
      }

      if (!open) return null

      return h(React.Fragment, null,
        h('style', { key: 'style' }, CSS),
        h('div', {
          className: 'dsh-wf-backdrop',
          onMouseDown: (event) => {
            if (event.target === event.currentTarget && !saving) setOpen(false)
          },
        },
        h('section', {
          className: 'dsh-wf-dialog',
          role: 'dialog',
          'aria-modal': 'true',
          'aria-labelledby': 'dsh-wf-dialog-title',
        },
        h('div', { className: 'dsh-wf-dialog-head' },
          h('h2', { id: 'dsh-wf-dialog-title', className: 'dsh-wf-dialog-title' }, t('settingsTitle')),
          h('button', {
            type: 'button',
            className: 'dsh-wf-close',
            'aria-label': t('cancel'),
            title: t('cancel'),
            disabled: saving,
            onClick: () => { setOpen(false) },
          }, '×')),
        h('p', { className: 'dsh-wf-dialog-desc' }, t('settingsDesc')),
        h('label', { className: 'dsh-wf-label', htmlFor: 'dsh-wf-hotkey-input' }, t('shortcutLabel')),
        h('input', {
          id: 'dsh-wf-hotkey-input',
          ref: inputRef,
          className: 'dsh-wf-input',
          value: draft,
          readOnly: true,
          placeholder: t('placeholder'),
          onKeyDown,
          spellCheck: false,
          autoComplete: 'off',
          'aria-invalid': error ? 'true' : undefined,
        }),
        h('div', { className: 'dsh-wf-hint' }, t('recorderHint')),
        error ? h('div', { className: 'dsh-wf-error', role: 'alert' }, error) : null,
        h('div', { className: 'dsh-wf-actions' },
          h('button', {
            type: 'button',
            className: 'dsh-wf-link',
            disabled: saving,
            onClick: () => { setDraft(DEFAULT_HOTKEY); setError('') },
          }, t('resetDefault')),
          h('button', {
            type: 'button',
            className: 'dsh-wf-link',
            disabled: saving,
            onClick: () => { setDraft(''); setError('') },
          }, t('clearShortcut')),
          h('span', { className: 'dsh-wf-spacer' }),
          h('button', {
            type: 'button',
            className: 'dsh-wf-btn',
            disabled: saving,
            onClick: () => { setOpen(false) },
          }, t('cancel')),
          h('button', {
            type: 'button',
            className: 'dsh-wf-btn dsh-wf-btn-primary',
            disabled: saving,
            onClick: () => { void save() },
          }, saving ? t('saving') : t('save')))))
      )
    }

    const CSS = `
.dsh-wf-backdrop {
  position: fixed;
  inset: 0;
  z-index: 100;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 24px;
  box-sizing: border-box;
  background: color-mix(in srgb, var(--dsw-alias-label-primary) 22%, transparent);
}
.dsh-wf-dialog {
  box-sizing: border-box;
  width: min(430px, 100%);
  padding: 22px 24px 20px;
  border: 1px solid var(--dsw-alias-border-l1);
  border-radius: 16px;
  background: var(--dsw-alias-bg-overlay);
  color: var(--dsw-alias-label-primary);
  box-shadow: var(--dsw-elevation-prominent, 0 20px 60px rgba(0, 0, 0, .22));
  font-size: 14px;
}
.dsh-wf-dialog-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}
.dsh-wf-dialog-title {
  margin: 0;
  font-size: 17px;
  font-weight: 600;
  line-height: 24px;
}
.dsh-wf-close {
  flex: none;
  width: 28px;
  height: 28px;
  padding: 0;
  border: 0;
  border-radius: 8px;
  background: transparent;
  color: var(--dsw-alias-label-secondary);
  font-size: 22px;
  line-height: 1;
  cursor: pointer;
}
.dsh-wf-close:hover { background: var(--dsw-alias-interactive-bg-hover); color: var(--dsw-alias-label-primary); }
.dsh-wf-dialog-desc {
  margin: 6px 0 16px;
  color: var(--dsw-alias-label-secondary);
  font-size: 13px;
  line-height: 20px;
}
.dsh-wf-label {
  display: block;
  margin-bottom: 6px;
  color: var(--dsw-alias-label-secondary);
  font-size: 12px;
  line-height: 16px;
}
.dsh-wf-input {
  box-sizing: border-box;
  width: 100%;
  height: 44px;
  padding: 0 14px;
  border: 1px solid var(--dsw-alias-border-l2);
  border-radius: 10px;
  background: var(--dsw-alias-bg-base);
  color: var(--dsw-alias-label-primary);
  font: inherit;
  font-size: 15px;
  font-variant-numeric: tabular-nums;
  text-align: center;
  cursor: pointer;
  outline: none;
}
.dsh-wf-input::placeholder { color: var(--dsw-alias-label-tertiary); font-size: 13px; }
.dsh-wf-input:focus {
  border-color: var(--dsw-alias-brand-primary);
  box-shadow: 0 0 0 3px color-mix(in srgb, var(--dsw-alias-brand-primary) 18%, transparent);
}
.dsh-wf-hint {
  margin-top: 7px;
  color: var(--dsw-alias-label-tertiary);
  font-size: 11px;
  line-height: 17px;
}
.dsh-wf-error {
  margin-top: 8px;
  color: var(--dsw-alias-state-error-primary);
  font-size: 12px;
  line-height: 18px;
}
.dsh-wf-actions {
  display: flex;
  align-items: center;
  gap: 4px;
  margin-top: 18px;
}
.dsh-wf-spacer { flex: 1; }
.dsh-wf-link {
  height: 30px;
  padding: 0 6px;
  border: 0;
  border-radius: 7px;
  background: transparent;
  color: var(--dsw-alias-label-secondary);
  font: inherit;
  font-size: 12px;
  cursor: pointer;
}
.dsh-wf-link:hover { background: var(--dsw-alias-interactive-bg-hover); color: var(--dsw-alias-label-primary); }
.dsh-wf-btn {
  height: 34px;
  padding: 0 14px;
  border: 1px solid var(--dsw-alias-border-l1);
  border-radius: 9px;
  background: transparent;
  color: var(--dsw-alias-label-primary);
  font: inherit;
  font-size: 13px;
  cursor: pointer;
}
.dsh-wf-btn:hover { background: var(--dsw-alias-interactive-bg-hover); }
.dsh-wf-btn-primary {
  border-color: transparent;
  background: var(--dsw-alias-brand-primary);
  color: var(--dsw-alias-bg-base);
  font-weight: 600;
}
.dsh-wf-btn-primary:hover { filter: brightness(1.06); background: var(--dsw-alias-brand-primary); }
.dsh-wf-dialog button:disabled { opacity: .5; cursor: default; }
.dsh-wf-dialog button:focus-visible { outline: 2px solid var(--dsw-alias-brand-primary); outline-offset: 2px; }
`

    return {
      inject: ['slots', 'locale'],
      apply(ctx) {
        ctx.effect(() => ctx.locale.register(NS, { zh, en }), 'window-fusion: locale')
        ctx.slots.inject('shell.overlay', () => ctx.slots.register({
          name: 'shell.overlay',
          id: 'window-fusion',
          order: 30,
          locale: NS,
        }, HotkeySettingsOverlay))
      },
    }
  },
})
