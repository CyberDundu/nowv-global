import { createPortal } from 'react-dom'
import { useCallback, useEffect, useRef, useState } from 'react'

type Conversation = {
  conversation_id: string
  other_user: {
    nowv_id: string
    display_name: string
  }
}

type CallRecord = {
  call_id: string
  conversation_id: string
  caller_id: string
  callee_id: string
  status: 'ringing' | 'accepted' | 'rejected' | 'ended' | 'missed' | 'cancelled'
}

type CallSignal = {
  signal_id: number
  sender_id: string
  signal_type: 'offer' | 'answer' | 'ice_candidate'
  payload: RTCSessionDescriptionInit | RTCIceCandidateInit
}

type CaptionMessage = {
  type: 'live_caption'
  transcription: string
  translation: string
  source_language: string
  target_language: string
}

type CaptionMode = 'original' | 'translated' | 'both'
type CallMode = 'audio' | 'video'

type CallPhase =
  | 'idle'
  | 'outgoing'
  | 'incoming'
  | 'connecting'
  | 'active'
  | 'ending'
  | 'error'

type Props = {
  selectedConversation: Conversation | null
  conversations: Conversation[]
}

const API = '/api/v1/calls'
const ICE_SERVERS: RTCIceServer[] = [
  { urls: 'stun:stun.l.google.com:19302' },
]

async function callRequest<T>(
  path: string,
  init: RequestInit = {},
): Promise<T> {
  const headers = new Headers(init.headers)

  if (init.body && !headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json')
  }

  const response = await fetch(path, {
    ...init,
    headers,
    credentials: 'include',
  })

  const data: unknown = await response.json().catch(() => null)

  if (!response.ok) {
    const detail =
      data && typeof data === 'object' && 'detail' in data
        ? (data as { detail: unknown }).detail
        : null

    throw new Error(
      typeof detail === 'string' ? detail : 'The call request failed.',
    )
  }

  return data as T
}

function post(path: string, body?: unknown) {
  return callRequest<unknown>(path, {
    method: 'POST',
    ...(body === undefined ? {} : { body: JSON.stringify(body) }),
  })
}

export default function LiveAudioCalls({
  selectedConversation,
  conversations,
}: Props) {
  const [phase, setPhase] = useState<CallPhase>('idle')
  const [call, setCall] = useState<CallRecord | null>(null)
  const [incomingCaller, setIncomingCaller] = useState('Someone')
  const [minimized, setMinimized] = useState(false)
  const [callError, setCallError] = useState('')
  const [muted, setMuted] = useState(false)
  const [videoCall, setVideoCall] = useState(false)
  const [cameraEnabled, setCameraEnabled] = useState(true)
  const [liveCaptions, setLiveCaptions] = useState(false)
  const [captionMode, setCaptionMode] = useState<CaptionMode>('both')
  const [latestCaption, setLatestCaption] = useState<CaptionMessage | null>(null)
  const [buttonPortal] = useState(() => document.createElement('div'))
  const selectedConversationId = selectedConversation?.conversation_id ?? null
  const acceptingRef = useRef(false)

  const callRef = useRef<CallRecord | null>(null)
  const phaseRef = useRef<CallPhase>('idle')
  const peerRef = useRef<RTCPeerConnection | null>(null)
  const localStreamRef = useRef<MediaStream | null>(null)
  const remoteAudioRef = useRef<HTMLAudioElement | null>(null)
  const localVideoRef = useRef<HTMLVideoElement | null>(null)
  const remoteVideoRef = useRef<HTMLVideoElement | null>(null)
  const remoteStreamRef = useRef<MediaStream | null>(null)
  const interpretationChannelRef = useRef<RTCDataChannel | null>(null)
  const signalCursorRef = useRef(0)
  const signalPollRef = useRef(false)
  const incomingPollRef = useRef(false)
  const pendingCandidatesRef = useRef<RTCIceCandidateInit[]>([])
  const mountedRef = useRef(true)
  const endingRef = useRef(false)

  const updatePhase = useCallback((next: CallPhase) => {
    phaseRef.current = next
    if (mountedRef.current) setPhase(next)
  }, [])

  const updateCall = useCallback((next: CallRecord | null) => {
    callRef.current = next
    if (mountedRef.current) setCall(next)
  }, [])

  const attachInterpretationChannel = useCallback((channel: RTCDataChannel) => {
    interpretationChannelRef.current = channel
    channel.onmessage = (event) => {
      try {
        const message = JSON.parse(String(event.data)) as CaptionMessage
        if (
          message.type === 'live_caption' &&
          typeof message.transcription === 'string' &&
          typeof message.translation === 'string' &&
          typeof message.source_language === 'string' &&
          typeof message.target_language === 'string'
        ) {
          setLatestCaption(message)
        }
      } catch {
        // Ignore malformed data-channel messages.
      }
    }
    channel.onclose = () => {
      if (interpretationChannelRef.current === channel) {
        interpretationChannelRef.current = null
      }
    }
  }, [])

  const cleanupMedia = useCallback(() => {
    const peer = peerRef.current
    peerRef.current = null

    interpretationChannelRef.current?.close()
    interpretationChannelRef.current = null
    setLiveCaptions(false)
    setLatestCaption(null)

    if (peer) {
      peer.ontrack = null
      peer.onicecandidate = null
      peer.onconnectionstatechange = null
      peer.ondatachannel = null
      peer.close()
    }

    localStreamRef.current?.getTracks().forEach((track) => track.stop())
    localStreamRef.current = null
    remoteStreamRef.current = null
    if (remoteAudioRef.current) remoteAudioRef.current.srcObject = null
    if (localVideoRef.current) localVideoRef.current.srcObject = null
    if (remoteVideoRef.current) remoteVideoRef.current.srcObject = null
    setVideoCall(false)
    setCameraEnabled(true)

    pendingCandidatesRef.current = []
    signalCursorRef.current = 0
    setMuted(false)
  }, [])

  const resetCall = useCallback(() => {
    cleanupMedia()
    setMinimized(false)
    updateCall(null)
    updatePhase('idle')
    setCallError('')
    endingRef.current = false
  }, [cleanupMedia, updateCall, updatePhase])

  const sendSignal = useCallback(
    async (
      callId: string,
      signalType: CallSignal['signal_type'],
      payload: RTCSessionDescriptionInit | RTCIceCandidateInit,
    ) => {
      await post(`${API}/${callId}/signals`, {
        signal_type: signalType,
        payload,
      })
    },
    [],
  )

  const createPeer = useCallback(
    async (callId: string, withVideo = false) => {
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: {
          echoCancellation: true,
          noiseSuppression: true,
          autoGainControl: true,
        },
        video: withVideo ? {
          facingMode: 'user',
          width: { ideal: 640 },
          height: { ideal: 480 },
          frameRate: { ideal: 24, max: 30 },
        } : false,
      })

      localStreamRef.current = stream
      if (withVideo && localVideoRef.current) {
        localVideoRef.current.srcObject = stream
      }

      const peer = new RTCPeerConnection({ iceServers: ICE_SERVERS })
      peer.ondatachannel = (event) => {
        if (event.channel.label === 'live-interpretation') {
          attachInterpretationChannel(event.channel)
        }
      }
      peerRef.current = peer

      stream.getTracks().forEach((track) => {
        peer.addTrack(track, stream)
      })

      peer.ontrack = (event) => {
        const remoteStream = event.streams[0] ?? new MediaStream([event.track])
        remoteStreamRef.current = remoteStream
        const audio = remoteAudioRef.current
        if (audio) {
          audio.srcObject = remoteStream
          void audio.play().catch(() => {
            setCallError('Tap the call panel to enable audio playback.')
          })
        }
        const video = remoteVideoRef.current
        if (video && withVideo) {
          video.srcObject = remoteStream
          void video.play().catch(() => {
            setCallError('Tap the call panel to enable video playback.')
          })
        }
      }

      peer.onicecandidate = (event) => {
        if (!event.candidate || !event.candidate.candidate) return

        void sendSignal(
          callId,
          'ice_candidate',
          event.candidate.toJSON(),
        ).catch((error: unknown) => {
          if (mountedRef.current) {
            setCallError(
              error instanceof Error
                ? error.message
                : 'Unable to send network information.',
            )
          }
        })
      }

      peer.onconnectionstatechange = () => {
        if (!mountedRef.current || endingRef.current) return

        if (peer.connectionState === 'connected') {
          updatePhase('active')
          setCallError('')
        } else if (peer.connectionState === 'connecting') {
          updatePhase('connecting')
        } else if (
          peer.connectionState === 'failed' ||
          peer.connectionState === 'disconnected'
        ) {
          updatePhase('connecting')
          setCallError('Connection interrupted. Trying to reconnect…')
        }
      }

      return peer
    },
    [attachInterpretationChannel, sendSignal, updatePhase],
  )

  const flushCandidates = useCallback(async (peer: RTCPeerConnection) => {
    if (!peer.remoteDescription) return

    const candidates = pendingCandidatesRef.current.splice(0)

    for (const candidate of candidates) {
      await peer.addIceCandidate(candidate)
    }
  }, [])

  const startCall = useCallback(async (mode: CallMode) => {
    const selected = selectedConversation

    if (!selected || phaseRef.current !== 'idle') return

    if (!navigator.mediaDevices?.getUserMedia) {
      setCallError('Microphone access requires HTTPS or localhost.')
      updatePhase('error')
      return
    }

    setCallError('')
    endingRef.current = false
    setVideoCall(mode === 'video')
    setCameraEnabled(true)
    updatePhase('outgoing')

    try {
      const result = await callRequest<{ call: CallRecord }>(API, {
        method: 'POST',
        body: JSON.stringify({
          conversation_id: selected.conversation_id,
          callee_id: selected.other_user.nowv_id,
        }),
      })

      updateCall(result.call)

      const peer = await createPeer(result.call.call_id, mode === 'video')
      const interpretationChannel = peer.createDataChannel('live-interpretation')
      attachInterpretationChannel(interpretationChannel)
      const offer = await peer.createOffer()
      await peer.setLocalDescription(offer)

      if (!peer.localDescription) {
        throw new Error('Unable to create the call offer.')
      }

      await sendSignal(
        result.call.call_id,
        'offer',
        peer.localDescription.toJSON(),
      )
    } catch (error) {
      const activeCall = callRef.current

      if (activeCall) {
        await post(`${API}/${activeCall.call_id}/cancel`).catch(() => undefined)
      }

      resetCall()
      setCallError(
        error instanceof Error ? error.message : 'Unable to start the call.',
      )
      updatePhase('error')
    }
  }, [
    attachInterpretationChannel,
    createPeer,
    resetCall,
    selectedConversation,
    sendSignal,
    updateCall,
    updatePhase,
  ])

  const acceptCall = useCallback(async () => {
    const activeCall = callRef.current

    if (!activeCall || phaseRef.current !== 'incoming') return

    acceptingRef.current = true
    setCallError('')
    endingRef.current = false
    updatePhase('connecting')

    let accepted = false

    try {
      // The invitation can arrive just before the caller finishes sending SDP.
      const offerDeadline = Date.now() + 8000
      let signals: { signals: CallSignal[] } = { signals: [] }
      let offerSignal: CallSignal | undefined

      while (!offerSignal && Date.now() < offerDeadline) {
        signals = await callRequest<{ signals: CallSignal[] }>(
          `${API}/${activeCall.call_id}/signals?after_signal_id=0`,
        )
        offerSignal = signals.signals.find(
          (signal) => signal.signal_type === 'offer',
        )

        if (!offerSignal) {
          await new Promise((resolve) => window.setTimeout(resolve, 250))
        }
      }

      if (!offerSignal) {
        throw new Error('The caller has not sent the audio offer yet. Please try again.')
      }

      // Obtain microphone permission before accepting the server-side call.
      const offerDescription = offerSignal.payload as RTCSessionDescriptionInit
      const withVideo = typeof offerDescription.sdp === 'string' &&
        /^m=video\s/m.test(offerDescription.sdp)
      setVideoCall(withVideo)
      setCameraEnabled(true)
      const peer = await createPeer(activeCall.call_id, withVideo)
      await post(`${API}/${activeCall.call_id}/accept`)
      accepted = true

        await peer.setRemoteDescription(offerDescription)

      await flushCandidates(peer)

      for (const signal of signals.signals) {
        if (signal.signal_type === 'ice_candidate') {
          await peer.addIceCandidate(
            signal.payload as RTCIceCandidateInit,
          )
        }
      }

      const answer = await peer.createAnswer()
      await peer.setLocalDescription(answer)

      if (!peer.localDescription) {
        throw new Error('Unable to create the call answer.')
      }

      await sendSignal(
        activeCall.call_id,
        'answer',
        peer.localDescription.toJSON(),
      )

      signalCursorRef.current = Math.max(
        0,
        ...signals.signals.map((signal) => signal.signal_id),
      )
    } catch (error) {
      if (accepted) {
        await post(`${API}/${activeCall.call_id}/end`).catch(() => undefined)
        resetCall()
        updatePhase('error')
      } else {
        cleanupMedia()
        updatePhase('incoming')
      }

      setCallError(
        error instanceof Error ? error.message : 'Unable to accept the call.',
      )
    } finally {
      acceptingRef.current = false
    }
  }, [
    cleanupMedia,
    createPeer,
    flushCandidates,
    resetCall,
    sendSignal,
    updatePhase,
  ])

  const rejectCall = useCallback(async () => {
    const activeCall = callRef.current
    if (!activeCall) return

    try {
      await post(`${API}/${activeCall.call_id}/reject`)
    } catch (error) {
      setCallError(
        error instanceof Error ? error.message : 'Unable to reject the call.',
      )
    } finally {
      resetCall()
    }
  }, [resetCall])

  const endCall = useCallback(async () => {
    const activeCall = callRef.current
    if (!activeCall || endingRef.current) return

    endingRef.current = true
    updatePhase('ending')

    try {
      const latest = await callRequest<{ call: CallRecord }>(
        `${API}/${activeCall.call_id}`,
      )
      const action = latest.call.status === 'ringing' ? 'cancel' : 'end'
      await post(`${API}/${activeCall.call_id}/${action}`)
    } catch (error) {
      setCallError(
        error instanceof Error ? error.message : 'Unable to end the call.',
      )
    } finally {
      resetCall()
    }
  }, [resetCall, updatePhase])

  const toggleMute = useCallback(() => {
    const stream = localStreamRef.current
    if (!stream) return

    const nextMuted = !muted
    stream.getAudioTracks().forEach((track) => {
      track.enabled = !nextMuted
    })
    setMuted(nextMuted)
  }, [muted])

  const toggleCamera = useCallback(() => {
    const tracks = localStreamRef.current?.getVideoTracks() ?? []
    if (tracks.length === 0) return
    const nextEnabled = !cameraEnabled
    tracks.forEach((track) => { track.enabled = nextEnabled })
    setCameraEnabled(nextEnabled)
  }, [cameraEnabled])

  useEffect(() => {
    if (!videoCall) return
    if (localVideoRef.current && localStreamRef.current) {
      localVideoRef.current.srcObject = localStreamRef.current
    }
    if (remoteVideoRef.current && remoteStreamRef.current) {
      remoteVideoRef.current.srcObject = remoteStreamRef.current
    }
  }, [videoCall, phase])

  // Attach the portal to the selected conversation header.
  useEffect(() => {
    if (!selectedConversationId) return
    const target = document.getElementById('nowv-live-call-button-slot')
    if (!target) return
    target.appendChild(buttonPortal)
    return () => buttonPortal.remove()
  }, [selectedConversationId, buttonPortal])

  // Poll for incoming invitations while the workspace is open.
  useEffect(() => {
    mountedRef.current = true

    const pollIncoming = async () => {
      if (
        incomingPollRef.current ||
        phaseRef.current !== 'idle' ||
        document.visibilityState === 'hidden'
      ) {
        return
      }

      incomingPollRef.current = true

      try {
        const result = await callRequest<{ calls: CallRecord[] }>(
          `${API}/incoming?limit=20`,
        )

        const invitation = result.calls[0]

        if (invitation && phaseRef.current === 'idle') {
          const caller = conversations.find(
            (item) => item.other_user.nowv_id === invitation.caller_id,
          )

          updateCall(invitation)
          setIncomingCaller(caller?.other_user.display_name ?? 'NowV member')
          setMinimized(false)
          updatePhase('incoming')
        }
      } catch {
        // A temporary polling error should not interrupt messaging.
      } finally {
        incomingPollRef.current = false
      }
    }

    void pollIncoming()
    const interval = window.setInterval(() => void pollIncoming(), 2000)

    return () => {
      mountedRef.current = false
      window.clearInterval(interval)
    }
  }, [conversations, updateCall, updatePhase])

  // Receive WebRTC signalling for the current call.
  useEffect(() => {
    if (!call || !['outgoing', 'connecting', 'active'].includes(phase)) {
      return
    }

    let cancelled = false

    const pollSignals = async () => {
      if (signalPollRef.current || cancelled || acceptingRef.current) return

      signalPollRef.current = true

      try {
        const result = await callRequest<{ signals: CallSignal[] }>(
          `${API}/${call.call_id}/signals?after_signal_id=${signalCursorRef.current}`,
        )

        for (const signal of result.signals) {
          signalCursorRef.current = Math.max(
            signalCursorRef.current,
            signal.signal_id,
          )

          if (cancelled) break

          const peer = peerRef.current

          if (signal.signal_type === 'answer' && peer && !peer.remoteDescription) {
            await peer.setRemoteDescription(
              signal.payload as RTCSessionDescriptionInit,
            )
            await flushCandidates(peer)
          } else if (signal.signal_type === 'ice_candidate') {
            const candidate = signal.payload as RTCIceCandidateInit

            if (peer?.remoteDescription) {
              await peer.addIceCandidate(candidate)
            } else {
              pendingCandidatesRef.current.push(candidate)
            }
          }
        }
      } catch (error) {
        if (!cancelled && mountedRef.current) {
          setCallError(
            error instanceof Error
              ? error.message
              : 'Unable to receive call signalling.',
          )
        }
      } finally {
        signalPollRef.current = false
      }
    }

    void pollSignals()
    const interval = window.setInterval(() => void pollSignals(), 500)

    return () => {
      cancelled = true
      window.clearInterval(interval)
    }
  }, [call, phase, flushCandidates])

  // Observe remote termination and missed/cancelled invitations.
  useEffect(() => {
    if (!call || phase === 'idle' || phase === 'error') {
      return
    }

    let cancelled = false

    const checkStatus = async () => {
      try {
        const result = await callRequest<{ call: CallRecord }>(
          `${API}/${call.call_id}`,
        )

        if (
          !cancelled &&
          (
            ['rejected', 'ended', 'missed', 'cancelled'].includes(result.call.status) ||
            (phase === 'incoming' && result.call.status !== 'ringing')
          )
        ) {
          resetCall()
        }
      } catch {
        // The signalling loop reports actionable connection errors.
      }
    }

    const interval = window.setInterval(() => void checkStatus(), 2500)

    return () => {
      cancelled = true
      window.clearInterval(interval)
    }
  }, [call, phase, resetCall])

  // Capture short finalized microphone segments for optional interpretation.
  useEffect(() => {
    if (
      !liveCaptions ||
      muted ||
      phase !== 'active' ||
      !call ||
      call.status !== 'accepted'
    ) {
      return
    }

    const stream = localStreamRef.current
    if (!stream || !stream.getAudioTracks().some((track) => track.enabled)) {
      return
    }

    if (typeof MediaRecorder === 'undefined') return
    const audioOnlyStream = new MediaStream(stream.getAudioTracks())

    const callId = call.call_id
    let cancelled = false
    let timer: number | undefined
    let recorder: MediaRecorder | null = null

    const scheduleNext = (delay = 250) => {
      if (!cancelled) {
        timer = window.setTimeout(captureSegment, delay)
      }
    }

    const captureSegment = () => {
      if (cancelled) return

      try {
        const supportedTypes = [
          'audio/webm',
          'audio/ogg',
          'audio/mp4',
          'audio/wav',
        ]
        const preferredType = supportedTypes.find((type) =>
          MediaRecorder.isTypeSupported(type),
        )
        recorder = preferredType
          ? new MediaRecorder(audioOnlyStream, { mimeType: preferredType })
          : new MediaRecorder(audioOnlyStream)

        const activeRecorder = recorder
        const chunks: BlobPart[] = []

        activeRecorder.ondataavailable = (event) => {
          if (event.data.size > 0) chunks.push(event.data)
        }

        activeRecorder.onstop = async () => {
          if (cancelled) return

          try {
            const mimeType = (
              activeRecorder.mimeType || preferredType || 'audio/webm'
            ).split(';')[0].trim()
            const blob = new Blob(chunks, { type: mimeType })

            if (blob.size === 0 || blob.size > 1024 * 1024) {
              scheduleNext()
              return
            }

            const form = new FormData()
            form.append('audio', blob, 'speech-segment')

            const response = await fetch(
              `${API}/${callId}/interpret`,
              {
                method: 'POST',
                credentials: 'include',
                body: form,
              },
            )

            if (!response.ok || cancelled) return

            const result = (await response.json()) as {
              transcription?: unknown
              translation?: unknown
              source_language?: unknown
              target_language?: unknown
            }

            if (
              cancelled ||
              typeof result.transcription !== 'string' ||
              typeof result.translation !== 'string' ||
              typeof result.source_language !== 'string' ||
              typeof result.target_language !== 'string'
            ) {
              return
            }

            const message: CaptionMessage = {
              type: 'live_caption',
              transcription: result.transcription,
              translation: result.translation,
              source_language: result.source_language,
              target_language: result.target_language,
            }

            if (cancelled) return

            setLatestCaption(message)

            const channel = interpretationChannelRef.current
            if (channel?.readyState === 'open') {
              channel.send(JSON.stringify(message))
            }
          } catch {
            // Translation failures must never interrupt the original call.
          } finally {
            scheduleNext()
          }
        }

        activeRecorder.start()
        timer = window.setTimeout(() => {
          if (activeRecorder.state !== 'inactive') {
            activeRecorder.stop()
          }
        }, 2500)
      } catch {
        scheduleNext(1500)
      }
    }

    captureSegment()

    return () => {
      cancelled = true
      if (timer !== undefined) window.clearTimeout(timer)
      if (recorder && recorder.state !== 'inactive') {
        recorder.stop()
      }
    }
  }, [call, liveCaptions, muted, phase])

  useEffect(() => {
    return () => {
      mountedRef.current = false
      cleanupMedia()
    }
  }, [cleanupMedia])

  const callerName =
    phase === 'incoming'
      ? incomingCaller
      : selectedConversation?.other_user.display_name ?? 'NowV member'

  return (
    <>
      {selectedConversation && selectedConversationId
        ? createPortal(
            <div className="flex items-center gap-2">
              <button type="button" onClick={() => void startCall('audio')}
                disabled={phase !== 'idle'} title="Start live audio call"
                className="shrink-0 rounded-lg bg-[#171717] px-3 py-2 text-sm font-semibold text-white disabled:opacity-40">
                Audio
              </button>
              <button type="button" onClick={() => void startCall('video')}
                disabled={phase !== 'idle'} title="Start live video call"
                className="shrink-0 rounded-lg bg-[#e66a25] px-3 py-2 text-sm font-semibold text-white disabled:opacity-40">
                Video
              </button>
            </div>,
            buttonPortal,
          )
        : null}

      {phase !== 'idle' && !(phase === 'incoming' && minimized) && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-4">
          <section
            role="dialog"
            aria-modal="true"
aria-label={videoCall ? "Live video call" : "Live audio call"}
className={`w-full ${videoCall ? "max-w-4xl" : "max-w-sm"} rounded-3xl bg-white p-7 text-center shadow-2xl`}
          >
            <div className="mx-auto flex h-16 w-16 items-center justify-center rounded-full bg-[#171717] text-xl font-bold text-white">
              {callerName.trim().split(/\s+/).slice(0, 2).map((part) => part[0]?.toUpperCase()).join('')}
            </div>

            <h2 className="mt-4 text-xl font-bold text-gray-900">
              {callerName}
            </h2>

            <p className="mt-2 text-sm text-gray-500">
{phase === 'incoming' && 'Incoming call'}
{phase === 'outgoing' && `Calling${videoCall ? ' with video' : ''}…`}
              {phase === 'connecting' && 'Connecting…'}
{phase === 'active' && (videoCall ? 'Live video call' : 'Live audio call')}
              {phase === 'ending' && 'Ending call…'}
              {phase === 'error' && 'Call unavailable'}
            </p>

            {callError && (
              <p role="alert" className="mt-3 text-xs leading-5 text-red-600">
                {callError}
              </p>
            )}

            <audio ref={remoteAudioRef} autoPlay playsInline />
            {videoCall && ['outgoing', 'connecting', 'active'].includes(phase) && (
              <div className="relative mt-5 aspect-video overflow-hidden rounded-2xl bg-gray-950">
                <video ref={remoteVideoRef} autoPlay playsInline muted
                  aria-label="Other participant video"
                  className="h-full w-full object-cover" />
                <div className="absolute bottom-3 right-3 h-24 w-32 overflow-hidden rounded-xl border-2 border-white bg-gray-800 shadow-lg sm:h-32 sm:w-44">
                  <video ref={localVideoRef} autoPlay playsInline muted
                    aria-label="Your camera preview"
                    className="h-full w-full object-cover" />
                </div>
              </div>
            )}
            {phase === 'active' && (
              <div className="mt-5 rounded-2xl border border-gray-200 p-4 text-left">
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <p className="text-sm font-semibold text-gray-900">Live translated captions</p>
                  <button
                    type="button"
                    onClick={() => {
                      setLiveCaptions((enabled) => !enabled)
                      setLatestCaption(null)
                    }}
                    className={`rounded-lg px-3 py-2 text-xs font-semibold ${
                      liveCaptions ? 'bg-green-100 text-green-800' : 'bg-gray-100 text-gray-700'
                    }`}
                  >
                    {liveCaptions ? 'Turn captions off' : 'Turn captions on'}
                  </button>
                </div>
                <p className="mt-1 text-xs text-gray-500">
                  Original call audio remains unchanged.
                </p>
                <div className="mt-3 flex flex-wrap gap-2">
                  <button type="button" onClick={() => setCaptionMode('original')} aria-pressed={captionMode === 'original'} className={`rounded-lg px-3 py-2 text-xs font-semibold ${captionMode === 'original' ? 'bg-[#171717] text-white' : 'bg-gray-100 text-gray-700'}`}>Original</button>
                  <button type="button" onClick={() => setCaptionMode('translated')} aria-pressed={captionMode === 'translated'} className={`rounded-lg px-3 py-2 text-xs font-semibold ${captionMode === 'translated' ? 'bg-[#171717] text-white' : 'bg-gray-100 text-gray-700'}`}>Translation</button>
                  <button type="button" onClick={() => setCaptionMode('both')} aria-pressed={captionMode === 'both'} className={`rounded-lg px-3 py-2 text-xs font-semibold ${captionMode === 'both' ? 'bg-[#171717] text-white' : 'bg-gray-100 text-gray-700'}`}>Both</button>
                </div>
                {liveCaptions && latestCaption && (
                  <div className="mt-3 space-y-2 text-sm">
                    {(captionMode === 'original' || captionMode === 'both') && (
                      <p className="text-gray-700"><span className="font-semibold">Original: </span>{latestCaption.transcription}</p>
                    )}
                    {(captionMode === 'translated' || captionMode === 'both') && (
                      <p className="text-gray-900"><span className="font-semibold">Translation: </span>{latestCaption.translation}</p>
                    )}
                    <p className="text-xs text-gray-400">{latestCaption.source_language} → {latestCaption.target_language}</p>
                  </div>
                )}
                {liveCaptions && !latestCaption && (
                  <p className="mt-3 text-xs text-gray-500">Listening for speech…</p>
                )}
              </div>
            )}

            <div className="mt-7 flex items-center justify-center gap-3">
              {phase === 'incoming' ? (
                <>
                  <button
                    type="button"
                    onClick={() => void rejectCall()}
                    className="rounded-xl bg-red-50 px-5 py-3 text-sm font-semibold text-red-700 hover:bg-red-100"
                  >
                    Decline
                  </button>
                  <button
                    type="button"
                    onClick={() => setMinimized(true)}
                    className="rounded-xl bg-gray-100 px-4 py-3 text-sm font-semibold text-gray-800 hover:bg-gray-200"
                  >
                    Minimize
                  </button>
                  <button
                    type="button"
                    onClick={() => void acceptCall()}
                    className="rounded-xl bg-green-600 px-5 py-3 text-sm font-semibold text-white hover:bg-green-700"
                  >
                    Accept
                  </button>
                </>
              ) : phase === 'active' ? (
                <>
                  {videoCall && (
                    <button type="button" onClick={toggleCamera}
                      className="rounded-xl bg-gray-100 px-4 py-3 text-sm font-semibold text-gray-800">
                      {cameraEnabled ? 'Turn camera off' : 'Turn camera on'}
                    </button>
                  )}
                  <button
                    type="button"
                    onClick={toggleMute}
                    className="rounded-xl bg-gray-100 px-5 py-3 text-sm font-semibold text-gray-800 hover:bg-gray-200"
                  >
                    {muted ? 'Unmute' : 'Mute'}
                  </button>
                  <button
                    type="button"
                    onClick={() => void endCall()}
                    className="rounded-xl bg-red-600 px-5 py-3 text-sm font-semibold text-white hover:bg-red-700"
                  >
                    End call
                  </button>
                </>
              ) : phase === 'error' ? (
                <button
                  type="button"
                  onClick={resetCall}
                  className="rounded-xl bg-gray-900 px-5 py-3 text-sm font-semibold text-white"
                >
                  Close
                </button>
              ) : (
                <button
                  type="button"
                  onClick={() => void endCall()}
                  disabled={phase === 'ending'}
                  className="rounded-xl bg-red-600 px-5 py-3 text-sm font-semibold text-white hover:bg-red-700 disabled:opacity-50"
                >
                  Cancel call
                </button>
              )}
            </div>
          </section>
        </div>
      )}
      {phase === 'incoming' && minimized && (
        <section
          role="status"
          aria-label="Incoming audio call"
          className="fixed bottom-4 left-4 right-4 z-50 mx-auto flex max-w-xl flex-wrap items-center justify-between gap-3 rounded-2xl border border-gray-200 bg-white p-4 shadow-2xl"
        >
          <div className="min-w-0 flex-1">
            <p className="text-sm font-bold text-gray-900">Incoming call</p>
            <p className="truncate text-sm text-gray-600">{incomingCaller} is calling you…</p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={() => setMinimized(false)}
              className="rounded-lg bg-gray-100 px-3 py-2 text-sm font-semibold text-gray-800 hover:bg-gray-200"
            >
              Show call
            </button>
            <button
              type="button"
              onClick={() => void rejectCall()}
              className="rounded-lg bg-red-50 px-3 py-2 text-sm font-semibold text-red-700 hover:bg-red-100"
            >
              Reject
            </button>
            <button
              type="button"
              onClick={() => { setMinimized(false); void acceptCall() }}
              className="rounded-lg bg-green-600 px-3 py-2 text-sm font-semibold text-white hover:bg-green-700"
            >
              Answer
            </button>
          </div>
        </section>
      )}
    </>
  )
}
