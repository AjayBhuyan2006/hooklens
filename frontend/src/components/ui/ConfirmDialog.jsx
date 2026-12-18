import { useState } from 'react'
import Button from './Button'
import Dialog from './Dialog'

/**
 * Asks before doing something that cannot be undone.
 *
 * `onConfirm` is async and does the work. While it runs both buttons are
 * disabled; if it throws, the message is shown here and the dialog stays open
 * so the user can retry or cancel. On success the parent closes the dialog.
 */
export default function ConfirmDialog({
  open,
  onClose,
  onConfirm,
  title,
  description,
  confirmLabel = 'Confirm',
  danger = false,
}) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState(null)

  function handleClose() {
    setError(null)
    onClose()
  }

  async function handleConfirm() {
    setBusy(true)
    setError(null)
    try {
      await onConfirm()
    } catch (caught) {
      setError(caught?.message ?? 'Something went wrong. Try again.')
    } finally {
      setBusy(false)
    }
  }

  return (
    <Dialog
      open={open}
      onClose={handleClose}
      title={title}
      description={description}
      busy={busy}
      footer={
        <>
          <Button onClick={handleClose} disabled={busy} data-autofocus>
            Cancel
          </Button>
          <Button
            variant={danger ? 'danger' : 'primary'}
            onClick={handleConfirm}
            loading={busy}
          >
            {confirmLabel}
          </Button>
        </>
      }
    >
      {error && (
        <p role="alert" className="rounded-md border border-danger/30 bg-danger/10 px-3 py-2 text-sm text-danger">
          {error}
        </p>
      )}
    </Dialog>
  )
}
