import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import App from './App'

describe('App', () => {
  it('renders the title and the estimates disclaimer', () => {
    render(<App />)
    expect(
      screen.getByRole('heading', { name: /transit connection analyzer/i }),
    ).toBeInTheDocument()
    expect(screen.getByText(/estimates of possible improvements/i)).toBeInTheDocument()
  })
})
