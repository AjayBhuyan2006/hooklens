import { useToast } from '../../hooks/useToast'
import { deleteHook } from '../../services/hookService'
import { hookLabel } from '../../utils/format'
import ConfirmDialog from '../ui/ConfirmDialog'

/** Confirms, deletes, then tells the parent so it can update the screen. */
export default function DeleteHookDialog({ hook, onClose, onDeleted }) {
  const toast = useToast()

  async function handleConfirm() {
    await deleteHook(hook.id)
    toast.success('Hook deleted')
    onDeleted(hook)
  }

  return (
    <ConfirmDialog
      open={hook !== null}
      onClose={onClose}
      onConfirm={handleConfirm}
      danger
      title="Delete this hook?"
      description={
        hook
          ? `“${hookLabel(hook)}” and every request it captured will be removed. Its URL will stop working. This cannot be undone.`
          : ''
      }
      confirmLabel="Delete hook"
    />
  )
}
