import { useContext } from 'react'
import { AuthContext } from '../auth/authContext'

/** const { status, user, login, register, verifyEmail, resetPassword, logout } = useAuth() */
export function useAuth() {
  const auth = useContext(AuthContext)
  if (!auth) throw new Error('useAuth must be used inside <AuthProvider>')
  return auth
}
