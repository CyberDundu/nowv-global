import { useEffect, useState } from 'react'
import {
  LiveKitRoom,
  VideoConference,
  RoomAudioRenderer,
  ControlBar,
} from '@livekit/components-react'
import '@livekit/components-styles'

export type LiveKitAccessResponse = {
  access: {
    server_url: string
    token: string
    expires_in_seconds: number
  }
}

type Props = {
  callId: string
  callType: 'voice' | 'video'
  fetchAccess: (callId: string) => Promise<LiveKitAccessResponse>
}

export default function LiveCallRoom({
  callId,
  callType,
  fetchAccess,
}: Props) {
  const [access, setAccess] = useState<LiveKitAccessResponse['access'] | null>(null)
  const [error, setError] = useState('')

  useEffect(() => {
    let active = true

    fetchAccess(callId)
      .then((result) => {
        if (active) setAccess(result.access)
      })
      .catch((err: unknown) => {
        if (active) {
          setError(err instanceof Error ? err.message : 'Unable to connect to the call.')
        }
      })

    return () => {
      active = false
    }
  }, [callId, fetchAccess])

  if (error) {
    return (
      <div role="alert" className="mt-3 rounded-xl bg-red-50 p-3 text-sm text-red-700">
        {error}
        <button
          type="button"
          onClick={() => {
            setError('')
            setAccess(null)
            fetchAccess(callId)
              .then((result) => setAccess(result.access))
              .catch((err: unknown) => {
                setError(err instanceof Error ? err.message : 'Unable to connect to the call.')
              })
          }}
          className="ml-3 font-semibold underline"
        >
          Retry
        </button>
      </div>
    )
  }

  if (!access) {
    return (
      <p className="mt-3 rounded-xl bg-gray-50 p-3 text-sm text-gray-600">
        Connecting to secure NowV call…
      </p>
    )
  }

  return (
    <div className="nowv-live-call mt-3 overflow-hidden rounded-xl bg-gray-950">
      <LiveKitRoom
        serverUrl={access.server_url}
        token={access.token}
        connect
        audio
        video={callType === 'video'}
        onError={(err) => setError(err.message)}
      >
        {callType === 'video' ? (
          <VideoConference />
        ) : (
          <>
          <div className="flex min-h-40 items-center justify-center text-sm text-white">
            Voice call connected
          </div>
          <ControlBar controls={{ microphone: true, camera: false, chat: false, screenShare: false, leave: false, settings: false }} />
          </>
        )}
        <RoomAudioRenderer />
      </LiveKitRoom>
    </div>
  )
}
