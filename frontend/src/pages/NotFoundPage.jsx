import { SearchX } from 'lucide-react'
import { Link } from 'react-router-dom'
import PageHeader from '../components/PageHeader'
import { EmptyState } from '../components/ui/States'

export default function NotFoundPage() {
  return (
    <>
      <PageHeader crumbs={[{ label: 'Page not found' }]} />
      <section className="rounded-xl border border-line bg-panel">
        <EmptyState
          icon={SearchX}
          title="This page does not exist"
          description="The address may be mistyped, or the page was moved."
          action={
            <Link to="/" className="text-sm text-accent hover:text-accent-strong">
              Go to the overview
            </Link>
          }
        />
      </section>
    </>
  )
}
