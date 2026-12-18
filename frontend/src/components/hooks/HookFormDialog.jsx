import { useState } from 'react'
import { ApiError } from '../../services/api'
import { createHook, updateHook } from '../../services/hookService'
import { useToast } from '../../hooks/useToast'
import { validateName, validateRelayUrl } from '../../utils/validation'
import Button from '../ui/Button'
import Dialog from '../ui/Dialog'
import { Switch, TextField } from '../ui/Fields'

/**
 * Creates a hook, or edits one when `hook` is given. The parent mounts it only
 * while it is needed, so every opening starts with fresh form state.
 *
 * onSaved(hook) is called with the hook the API returned.
 */
export default function HookFormDialog({ hook = null, onClose, onSaved }) {
  const editing = hook !== null
  const toast = useToast()

  const initial = {
    name: hook?.name ?? '',
    relayUrl: hook?.relay_url ?? '',
    isActive: hook?.is_active ?? true,
  }
  const [name, setName] = useState(initial.name)
  const [relayUrl, setRelayUrl] = useState(initial.relayUrl)
  const [isActive, setIsActive] = useState(initial.isActive)
  const [errors, setErrors] = useState({})
  const [formError, setFormError] = useState(null)
  const [saving, setSaving] = useState(false)

  const dirty =
    name.trim() !== initial.name ||
    relayUrl.trim() !== initial.relayUrl ||
    isActive !== initial.isActive

  async function handleSubmit(event) {
    event.preventDefault()
    const found = {}
    const nameError = validateName(name)
    const relayError = validateRelayUrl(relayUrl)
    if (nameError) found.name = nameError
    if (relayError) found.relay_url = relayError
    setErrors(found)
    setFormError(null)
    if (Object.keys(found).length > 0) return

    setSaving(true)
    try {
      let saved
      if (editing) {
        // Send only what changed. Clearing a text field sends null.
        const changes = {}
        if (name.trim() !== initial.name) changes.name = name.trim() || null
        if (relayUrl.trim() !== initial.relayUrl) changes.relay_url = relayUrl.trim() || null
        if (isActive !== initial.isActive) changes.is_active = isActive
        saved = await updateHook(hook.id, changes)
        toast.success('Changes saved')
      } else {
        saved = await createHook({ name: name.trim(), relayUrl: relayUrl.trim() })
        toast.success('Hook created')
      }
      onSaved(saved)
    } catch (caught) {
      if (caught instanceof ApiError && Object.keys(caught.fieldErrors).length > 0) {
        setErrors(caught.fieldErrors)
      } else {
        setFormError(caught?.message ?? 'Something went wrong. Try again.')
      }
    } finally {
      setSaving(false)
    }
  }

  return (
    <Dialog
      open
      onClose={onClose}
      busy={saving}
      title={editing ? 'Edit hook' : 'Create hook'}
      description={
        editing
          ? 'Changes apply to new requests straight away.'
          : 'You get a unique URL. Anything sent to it is captured here.'
      }
    >
      <form onSubmit={handleSubmit} noValidate className="space-y-4">
        <TextField
          label="Name"
          value={name}
          onChange={(event) => setName(event.target.value)}
          error={errors.name}
          placeholder="Stripe payments"
          maxLength={150}
          autoComplete="off"
          disabled={saving}
          data-autofocus
        />
        <TextField
          label="Relay URL (optional)"
          value={relayUrl}
          onChange={(event) => setRelayUrl(event.target.value)}
          error={errors.relay_url}
          placeholder="https://example.com/webhook"
          inputMode="url"
          autoComplete="off"
          spellCheck={false}
          disabled={saving}
          hint="Every request this hook receives is forwarded here after it is saved. Leave empty to only capture."
        />
        {editing && (
          <Switch
            checked={isActive}
            onChange={setIsActive}
            disabled={saving}
            label="Active"
            description="Inactive hooks refuse new requests with a 403."
          />
        )}
        {formError && (
          <p role="alert" className="rounded-md border border-danger/30 bg-danger/10 px-3 py-2 text-sm text-danger">
            {formError}
          </p>
        )}
        <div className="flex justify-end gap-2 pt-1">
          <Button onClick={onClose} disabled={saving}>
            Cancel
          </Button>
          <Button type="submit" variant="primary" loading={saving} disabled={editing && !dirty}>
            {editing ? 'Save changes' : 'Create hook'}
          </Button>
        </div>
      </form>
    </Dialog>
  )
}
