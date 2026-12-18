import { createContext } from 'react'

/**
 * status: 'loading'        asking the API who is signed in
 *         'authenticated'  `user` is set
 *         'anonymous'      nobody is signed in (`expired` says the session ended)
 *         'error'          the API could not be reached
 */
export const AuthContext = createContext(null)
