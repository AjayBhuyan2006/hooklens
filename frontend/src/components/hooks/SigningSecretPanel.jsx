import { KeyRound, RotateCw, ShieldCheck, Trash2 } from 'lucide-react'
import { useState } from 'react'
import { useToast } from '../../hooks/useToast'
import { createSigningSecret, removeSigningSecret, updateHook } from '../../services/hookService'
import Button from '../ui/Button'
import ConfirmDialog from '../ui/ConfirmDialog'
import CopyButton from '../ui/CopyButton'
import Dialog from '../ui/Dialog'
import { Switch } from '../ui/Fields'

/** The one place the header format is written for users. */
export const SIGNATURE_HEADER = 'X-HookLens-Signature'

/**
 * Signature verification for one hook (HMAC-SHA256).
 *
 * The server shows a secret ONCE, right after creating or rotating it, then
 * only remembers it encrypted. This component therefore keeps the secret in
 * memory only while the "copy it now" dialog is open and never stores it.
 *
 * `onChanged(hook)` receives the updated hook after every change.
 */
export default function SigningSecretPanel({ hook, onChanged }) {
  const toast = useToast()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState(null)
  const [revealed, setRevealed] = useState(null) // the secret, while the dialog is open
  const [confirming, setConfirming] = useState(null) // 'rotate' | 'remove' | null

  async function run(action) {
    setBusy(true)
    setError(null)
    try {
      await action()
    } catch (caught) {
      setError(caught?.message ?? 'Something went wrong. Try again.')
    } finally {
      setBusy(false)
    }
  }

  async function createOrRotate() {
    const result = await createSigningSecret(hook.id)
    setConfirming(null)
    setRevealed(result.signing_secret)
    onChanged(result.hook)
  }

  async function remove() {
    const updated = await removeSigningSecret(hook.id)
    setConfirming(null)
    onChanged(updated)
    toast.success('Signing secret removed')
  }

  async function toggleRequired(value) {
    await run(async () => {
      const updated = await updateHook(hook.id, { signature_required: value })
      onChanged(updated)
      toast.success(value ? 'Unsigned requests are now rejected' : 'Signature check is off')
    })
  }

  return (
    <section className="mt-6 rounded-xl border border-line bg-panel px-4 py-4 sm:px-5" aria-labelledby="signing-title">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <h2 id="signing-title" className="flex items-center gap-2 text-base font-medium text-ink">
            <ShieldCheck className="size-4 text-mute" aria-hidden="true" />
            Signature check
          </h2>
          <p className="mt-1 max-w-xl text-sm leading-5 text-mute">
            Reject requests that were not signed with a secret only you and the sender know.
            Requests that fail the check are refused with 401 and are not saved.
          </p>
        </div>
        {hook.has_signing_secret ? (
          <div className="flex gap-2">
            <Button size="sm" onClick={() => setConfirming('rotate')} disabled={busy}>
              <RotateCw className="size-3.5" aria-hidden="true" />
              Rotate secret
            </Button>
            <Button size="sm" variant="danger" onClick={() => setConfirming('remove')} disabled={busy}>
              <Trash2 className="size-3.5" aria-hidden="true" />
              Remove
            </Button>
          </div>
        ) : (
          <Button size="sm" variant="primary" loading={busy} onClick={() => run(createOrRotate)}>
            <KeyRound className="size-3.5" aria-hidden="true" />
            Create signing secret
          </Button>
        )}
      </div>

      {error && (
        <p role="alert" className="mt-3 rounded-md border border-danger/30 bg-danger/10 px-3 py-2 text-sm text-danger">
          {error}
        </p>
      )}

      {hook.has_signing_secret && (
        <div className="mt-4 space-y-4 border-t border-line pt-4">
          <Switch
            checked={hook.signature_required}
            onChange={toggleRequired}
            disabled={busy}
            label="Require a valid signature"
            description={
              hook.signature_required
                ? 'Unsigned or wrongly signed requests are refused.'
                : 'Off: every request is accepted, signed or not.'
            }
          />
          <p className="text-[13px] leading-5 text-mute">
            The sender computes <code className="font-mono text-ink-soft">HMAC-SHA256</code> of the exact request body with
            the secret and sends it as{' '}
            <code className="font-mono text-ink-soft">{SIGNATURE_HEADER}: sha256=&lt;64 hex characters&gt;</code>. This is
            HookLens&apos;s own format, not the Stripe or GitHub one.
          </p>
        </div>
      )}

      <ConfirmDialog
        open={confirming === 'rotate'}
        onClose={() => setConfirming(null)}
        onConfirm={createOrRotate}
        title="Rotate the signing secret?"
        description="A new secret replaces the old one immediately. Senders still using the old secret will be refused while the signature check is on."
        confirmLabel="Rotate secret"
        danger
      />
      <ConfirmDialog
        open={confirming === 'remove'}
        onClose={() => setConfirming(null)}
        onConfirm={remove}
        title="Remove the signing secret?"
        description="The signature check is switched off too, so this hook accepts unsigned requests again."
        confirmLabel="Remove secret"
        danger
      />

      <Dialog
        open={revealed !== null}
        onClose={() => setRevealed(null)}
        title="Copy your signing secret now"
        description="This is the only time it is shown. HookLens keeps it encrypted and cannot show it again; if you lose it, rotate to get a new one."
        footer={
          <Button variant="primary" onClick={() => setRevealed(null)} data-autofocus>
            I have saved it
          </Button>
        }
      >
        <div className="flex flex-col gap-2 sm:flex-row sm:items-center">
          <code
            data-testid="revealed-secret"
            className="min-w-0 flex-1 rounded border border-line bg-ground px-2.5 py-1.5 font-mono text-[13px] break-all text-ink"
          >
            {revealed}
          </code>
          <CopyButton text={revealed ?? ''} label="Copy secret" className="self-start" />
        </div>
        <p className="mt-3 text-[13px] text-mute">
          Turn on &ldquo;Require a valid signature&rdquo; once your sender signs its requests.
        </p>
      </Dialog>
    </section>
  )
}
