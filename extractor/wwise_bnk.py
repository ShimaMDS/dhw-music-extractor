"""Our own Wwise soundbank reader for the DHW music extractor (Wwise v125, as used by DMC5).

`BinBank(bnk_bytes)` parses the BKHD / DIDX / DATA / HIRC chunks of a `.bnk` and builds the same model that
`Bank` in extract_dmc5_music.py builds from wwiser's XML dump: `objs`, `kind(i)`, `event_target(id)`, `walk(id)`,
`nodes`, `decision_tree(...)`, `pl_item(...)`. `tests/compare_banks.py` proves the two are equal on the DMC5 banks.

The byte layout was worked out by dumping banks with wwiser (which shows every field and its offset) and checking
this parser field by field against those dumps. No wwiser code is used here (wwiser has no licence).

HIRC objects this reader understands: State, Action (only the target id), Event, Music Segment / Track / Switch
Container / Random-Sequence Container. Every other object type is kept as `{id, kind}` and skipped by its size.

Format notes (v125, little endian):
  chunk      = 4cc tag + u32 size + body
  HIRC body  = u32 count, then per object: u8 type, u32 size, body (body starts with the object's u32 id)
  "var"      = big-endian base-128 integer (7 bits per byte, bit 7 = more bytes follow)
  ids        = u32; wwiser shows 0xFFFFFFFF as -1, and so do we (the extractor compares against -1)
"""
import struct


class BinBankError(Exception):
    pass


# ------------------------------------------------------------------------------------------------ enum names
# Names exactly as wwiser's `valuefmt` shows them for v125 (the model stores the text between the brackets).
# A value the table doesn't know is shown as '?', like wwiser does.

CURVE = {0: 'Log3', 1: 'Sine', 2: 'Log1', 3: 'InvSCurve', 4: 'Linear', 5: 'SCurve', 6: 'Exp1', 7: 'SineRecip',
         8: 'Exp3', 9: 'Constant'}                                      # AkCurveInterpolation (graph Interp, fades)
SYNC = {0: 'Immediate', 1: 'NextGrid', 2: 'NextBar', 3: 'NextBeat', 4: 'NextMarker', 5: 'NextUserMarker',
        6: 'EntryMarker', 7: 'ExitMarker', 8: 'ExitNever', 9: 'LastExitPosition'}
ENTRY = {0: 'EntryMarker', 1: 'SameTime', 2: 'RandomMarker', 3: 'RandomUserMarker', 4: 'LastExitTime'}
RS_TYPE = {0: 'ContinuousSequence', 1: 'StepSequence', 2: 'ContinuousRandom', 3: 'StepRandom', -1: 'None'}
TRACK_TYPE = {0: 'Normal', 1: 'Random', 2: 'Sequence', 3: 'Switch'}
CLIP_AUTO = {0: 'Volume', 1: 'LPF', 2: 'HPF', 3: 'FadeIn', 4: 'FadeOut'}
SCALING = {0: 'None', 2: 'dB', 3: 'Log', 4: 'dBToLin'}
ACCUM = {0: 'Exclusive', 1: 'Additive', 2: 'Multiply'}
STREAM_TYPE = {0: 'Data/bnk', 1: 'PrefetchStreaming', 2: 'Streaming'}
# AkPropID: ids of the NodeInitialParams property bundle
PROP_ID = {0: 'Volume', 1: 'LFE', 2: 'Pitch', 3: 'LPF', 4: 'HPF', 5: 'BusVolume', 6: 'MakeUpGain', 7: 'Priority',
           8: 'PriorityDistanceOffset', 9: 'FeedbackVolume', 10: 'FeedbackLPF', 11: 'MuteRatio', 12: 'PAN_LR',
           13: 'PAN_FR', 14: 'CenterPCT', 15: 'DelayTime', 16: 'TransitionTime', 17: 'Probability',
           18: 'DialogueMode', 19: 'UserAuxSendVolume0', 20: 'UserAuxSendVolume1', 21: 'UserAuxSendVolume2',
           22: 'UserAuxSendVolume3', 23: 'GameAuxSendVolume', 24: 'OutputBusVolume', 25: 'OutputBusHPF',
           26: 'OutputBusLPF', 27: 'HDRBusThreshold', 28: 'HDRBusRatio', 29: 'HDRBusReleaseTime',
           30: 'HDRBusGameParam', 31: 'HDRBusGameParamMin', 32: 'HDRBusGameParamMax', 33: 'HDRActiveRange',
           34: 'LoopStart', 35: 'LoopEnd', 36: 'TrimInTime', 37: 'TrimOutTime', 38: 'FadeInTime',
           39: 'FadeOutTime', 40: 'FadeInCurve', 41: 'FadeOutCurve', 42: 'LoopCrossfadeDuration',
           43: 'CrossfadeUpCurve', 44: 'CrossfadeDownCurve', 45: 'MidiTrackingRootNote', 46: 'MidiPlayOnNoteType',
           47: 'MidiTransposition', 48: 'MidiVelocityOffset', 49: 'MidiKeyRangeMin', 50: 'MidiKeyRangeMax',
           51: 'MidiVelocityRangeMin', 52: 'MidiVelocityRangeMax', 53: 'MidiChannelMask', 54: 'PlaybackSpeed',
           55: 'MidiTempoSource', 56: 'MidiTargetNode', 57: 'AttachedPluginFXID', 58: 'Loop', 59: 'InitialDelay'}
# AkRTPC_ParameterID: used by RTPC curves (ParamID) and by CAkState property bundles ("states are mini-RTPCs")
PARAM_ID = {0: 'Volume', 1: 'LFE', 2: 'Pitch', 3: 'LPF', 4: 'HPF', 5: 'BusVolume', 6: 'InitialDelay',
            7: 'MakeUpGain', 8: 'FeedbackVolume', 9: 'FeedbackLowpass', 10: 'FeedbackPitch',
            11: 'MidiTransposition', 12: 'MidiVelocityOffset', 13: 'PlaybackSpeed', 14: 'MuteRatio',
            15: 'PlayMechanismSpecialTransitionsValue', 16: 'MaxNumInstances', 17: 'Priority',
            18: 'Position_PAN_X_2D', 19: 'Position_PAN_Y_2D', 20: 'Position_PAN_X_3D', 21: 'Position_PAN_Y_3D',
            22: 'Position_PAN_Z_3D', 23: 'PositioningType', 24: 'Positioning_Divergence_Center_PCT',
            25: 'Positioning_Cone_Attenuation_ON_OFF', 26: 'Positioning_Cone_Attenuation',
            27: 'Positioning_Cone_LPF', 28: 'Positioning_Cone_HPF', 29: 'BypassFX0', 30: 'BypassFX1',
            31: 'BypassFX2', 32: 'BypassFX3', 33: 'BypassAllFX', 34: 'HDRBusThreshold', 35: 'HDRBusReleaseTime',
            36: 'HDRBusRatio', 37: 'HDRActiveRange', 38: 'GameAuxSendVolume', 39: 'UserAuxSendVolume0',
            40: 'UserAuxSendVolume1', 41: 'UserAuxSendVolume2', 42: 'UserAuxSendVolume3', 43: 'OutputBusVolume',
            44: 'OutputBusHPF', 45: 'OutputBusLPF', 46: 'Attenuation', 47: 'UserAuxSendLPF0',
            48: 'UserAuxSendLPF1', 49: 'UserAuxSendLPF2', 50: 'UserAuxSendLPF3', 51: 'UserAuxSendHPF0',
            52: 'UserAuxSendHPF1', 53: 'UserAuxSendHPF2', 54: 'UserAuxSendHPF3', 55: 'GameAuxSendLPF',
            56: 'GameAuxSendHPF', 60: 'Unknown/Custom?', 61: 'Unknown/Custom?', 62: 'Unknown/Custom?',
            64: 'Unknown/Custom?', 65: 'Unknown/Custom?'}

# HIRC object type -> the class name wwiser shows (what `kind(i)` returns)
HIRC_KIND = {1: 'CAkState', 2: 'CAkSound', 3: 'CAkAction', 4: 'CAkEvent', 5: 'CAkRanSeqCntr', 6: 'CAkSwitchCntr',
             7: 'CAkActorMixer', 8: 'CAkBus', 9: 'CAkLayerCntr', 10: 'CAkMusicSegment', 11: 'CAkMusicTrack',
             12: 'CAkMusicSwitchCntr', 13: 'CAkMusicRanSeqCntr', 14: 'CAkAttenuation', 15: 'CAkDialogueEvent',
             16: 'CAkFeedbackBus', 17: 'CAkFeedbackNode', 18: 'CAkFxShareSet', 19: 'CAkFxCustom',
             20: 'CAkAuxBus', 21: 'CAkLFOModulator', 22: 'CAkEnvelopeModulator', 23: 'CAkAudioDevice'}
# Action type (u16) -> class name. Only the common ones; every action reads its target the same way.
ACTION_KIND = {0x0403: 'CAkActionPlay', 0x0503: 'CAkActionPlayAndContinue'}
ACTION_KIND_BY_GROUP = {0x01: 'CAkActionStop', 0x02: 'CAkActionPause', 0x03: 'CAkActionResume',
                        0x04: 'CAkActionPlay', 0x06: 'CAkActionMute', 0x07: 'CAkActionMute',
                        0x08: 'CAkActionSetAkProp', 0x09: 'CAkActionSetAkProp', 0x0A: 'CAkActionSetAkProp',
                        0x0B: 'CAkActionSetAkProp', 0x0E: 'CAkActionSetAkProp', 0x0F: 'CAkActionSetAkProp',
                        0x12: 'CAkActionSetState', 0x19: 'CAkActionSetSwitch', 0x1C: 'CAkActionBreak'}


def _action_kind(action_type):
    return ACTION_KIND.get(action_type) or ACTION_KIND_BY_GROUP.get(action_type >> 8, 'CAkAction')


def lin_db_to_gain(v):
    """v125 curve scaling 'dB': the stored value v in [-1, 1] means gain (v + 1); -1 = mute."""
    return max(0.0, min(2.0, v + 1.0))


# ------------------------------------------------------------------------------------------------ byte cursor

class _Cur:
    """Little-endian reader over data[pos:end]; reading past `end` is an error (a wrong layout shows up at once)."""

    def __init__(self, data, pos, end):
        self.d, self.p, self.end = data, pos, end

    def _t(self, fmt):
        size = struct.calcsize(fmt)
        if self.p + size > self.end:
            raise BinBankError('read past the end of the object at 0x%x' % self.p)
        v = struct.unpack_from(fmt, self.d, self.p)[0]
        self.p += size
        return v

    def u8(self):
        return self._t('<B')

    def u16(self):
        return self._t('<H')

    def s16(self):
        return self._t('<h')

    def s32(self):
        return self._t('<i')

    def f32(self):
        return self._t('<f')

    def d64(self):
        return self._t('<d')

    def u32(self):
        """An id or a plain u32: wwiser shows 0xFFFFFFFF as -1."""
        v = self._t('<I')
        return -1 if v == 0xFFFFFFFF else v

    def raw32(self):
        return self._t('<I')

    def var(self):
        v = self.u8()
        out = v & 0x7F
        n = 0
        while v & 0x80 and n < 10:
            v = self.u8()
            out = (out << 7) | (v & 0x7F)
            n += 1
        return out

    def skip(self, n):
        if n < 0 or self.p + n > self.end:
            raise BinBankError('skip past the end of the object at 0x%x' % self.p)
        self.p += n

    def string(self, n):
        if self.p + n > self.end:
            raise BinBankError('string past the end of the object at 0x%x' % self.p)
        s = self.d[self.p:self.p + n]
        self.p += n
        return s.rstrip(b'\0').decode('utf-8', 'replace')


# ------------------------------------------------------------------------------------------------ shared pieces

def _prop_value(raw):
    """NodeInitialParams value: a union of f32 / u32. Like wwiser: high bit patterns are floats, low ones integers
    (Loop, ...)."""
    if raw > 0x10000000:
        return struct.unpack('<f', struct.pack('<I', raw))[0]
    return float(raw)


def _prop_bundle(c):
    """AkPropBundle<AkPropValue,unsigned char>: u8 count, then all ids (u8), then all values (4 bytes)."""
    n = c.u8()
    ids = [c.u8() for _ in range(n)]
    return {PROP_ID.get(i, '?'): _prop_value(c.raw32()) for i in ids}


def _ranged_bundle(c):
    """AkPropBundle<RANGED_MODIFIERS<AkPropValue>>: u8 count, ids (u8), then (min, max) 4-byte pairs. Unused."""
    n = c.u8()
    c.skip(n)
    c.skip(8 * n)


def _graph(c, n):
    """n AkRTPCGraphPoint: f32 From, f32 To, u32 Interp."""
    pts = []
    for _ in range(n):
        x, y, interp = c.f32(), c.f32(), c.raw32()
        pts.append([x, y, CURVE.get(interp, '?')])
    return pts


def _fade(c):
    """AkMusicFade: s32 transitionTime, u32 eFadeCurve, s32 iFadeOffset."""
    t, curve, off = c.s32(), c.raw32(), c.s32()
    return dict(time_ms=t, curve=CURVE.get(curve, '?'), offset_ms=off)


def _node_base_params(c, feedback):
    """NodeBaseParams (v125): effects, bus, priority bits, NodeInitialParams, positioning, aux, advanced settings,
    StateChunk, InitialRTPC (+ the feedback bus id when the bank header says feedback is in the bank).
    Returns {props, rtpc, state_groups}; rtpc is already in the model's final form."""
    c.u8()                                   # NodeInitialFxParams.bIsOverrideParentFX
    n_fx = c.u8()                            # uNumFx
    if n_fx:
        c.u8()                               # bitsFXBypass
        for _ in range(n_fx):                # FXChunk: u8 index, u32 fxID, u8 bIsShareSet, u8 bIsRendered
            c.skip(7)
    c.u8()                                   # bOverrideAttachmentParams
    c.skip(4 + 4 + 1)                        # OverrideBusId, DirectParentID, priority byBitVector
    props = _prop_bundle(c)                  # NodeInitialParams: the plain bundle ...
    _ranged_bundle(c)                        # ... and the ranged one
    _positioning(c)
    aux = c.u8()                             # AuxParams.byBitVector; bit 3 = has aux sends
    if aux & 0x08:
        c.skip(4 * 4)                        # 4 auxID
    c.skip(1 + 1 + 2 + 1 + 1)                # AdvSettingsParams: bits, virtual queue, max instances, below threshold, bits
    state_groups = _state_chunk(c)
    rtpc = _initial_rtpc(c)
    if feedback:
        c.skip(4)                            # FeedbackInfo.BusId
    return dict(props=props, rtpc=rtpc, state_groups=state_groups)


def _positioning(c):
    """PositioningParams: one bits byte (bit 0 = override parent, bit 4 = 3D available); a 3D block follows only
    when both are set (never in the DMC5 music banks, but cheap to read)."""
    bits = c.u8()
    if not (bits & 1 and bits & 0x10):
        return
    bits3d = c.u8()                          # uBits3d; bit 4 = position type (1 = emitter, no path data)
    c.skip(4)                                # uAttenuationID
    if (bits3d >> 4) & 1:
        return
    c.skip(1 + 4)                            # ePathMode, TransitionTime
    n_vertices = c.raw32()
    c.skip(16 * n_vertices)                  # AkPathVertex: X Y Z f32 + s32 Duration
    n_items = c.raw32()
    c.skip(8 * n_items)                      # AkPathListItemOffset: u32 offset, u32 count
    c.skip(12 * n_items)                     # Ak3DAutomationParams: 3 x f32 range


def _state_chunk(c):
    """StateChunk: var nProps {var PropertyId, u8 accumType}; var nGroups {u32 group, u8 syncType, var nStates
    {u32 stateID, u32 stateInstanceID}}. Returns [(group, [(state, instance), ...]), ...]."""
    for _ in range(c.var()):
        c.var()
        c.u8()
    groups = []
    for _ in range(c.var()):
        gid = c.u32()
        c.u8()
        states = []
        for _ in range(c.var()):
            sid = c.u32()
            states.append((sid, c.u32()))
        groups.append((gid, states))
    return groups


def _initial_rtpc(c):
    """InitialRTPC: u16 count, per RTPC: u32 RTPCID, u8 type, u8 accum, var ParamID, u32 curveID, u8 eScaling,
    u16 point count, points. dB-scaled curves are converted to gains (the model's `curve_gain`)."""
    out = []
    for _ in range(c.u16()):
        rtpc_id = c.u32()
        c.u8()                               # rtpcType
        accum = c.u8()
        param = c.var()
        c.u32()                              # rtpcCurveID
        scaling = c.u8()
        pts = _graph(c, c.u16())
        scaling_name = SCALING.get(scaling, '?')
        if scaling_name == 'dB':
            pts = [[x, round(lin_db_to_gain(y), 5), i] for x, y, i in pts]
        out.append(dict(rtpc_id=rtpc_id, param=PARAM_ID.get(param, '?'), scaling=scaling_name,
                        accum=ACCUM.get(accum, '?'), curve_gain=pts))
    return out


def _music_node_params(c, feedback):
    """MusicNodeParams: u8 flags, NodeBaseParams, Children (u32 n + ids), AkMeterInfo, u8 meter flag,
    stingers (6 x u32 each). Returns the NodeBaseParams dict plus children and meter."""
    c.u8()                                   # uFlags
    base = _node_base_params(c, feedback)
    base['children'] = [c.u32() for _ in range(c.raw32())]
    grid_period, grid_offset = c.d64(), c.d64()
    tempo, beats, beat_value = c.f32(), c.u8(), c.u8()
    flag = c.u8()                            # bMeterInfoFlag: 0 = inherit the parent's meter
    base['meter'] = dict(tempo=tempo, beats_per_bar=beats, beat_value=beat_value, grid_ms=grid_period,
                         grid_offset_ms=grid_offset) if flag else None
    c.skip(24 * c.raw32())                   # CAkStinger: trigger, segment, syncPlayAt, cueFilter, dontRepeat, lookAhead
    return base


def _transition_rules(c):
    """MusicTransNodeParams' rule list (after MusicNodeParams): u32 count, then per rule the src / dst ids, the
    source rule, the destination rule, and an optional transition object (a segment played between the two)."""
    rules = []
    for _ in range(c.raw32()):
        src = [c.u32() for _ in range(c.raw32())]
        dst = [c.u32() for _ in range(c.raw32())]
        s_fade = _fade(c)                    # AkMusicTransSrcRule: fade, sync type, cue filter, bPlayPostExit
        s_sync = c.raw32()
        s_cue = c.u32()
        s_post = c.u8()
        d_fade = _fade(c)                    # AkMusicTransDstRule: fade, cue filter, jump-to, entry type, flags
        d_cue = c.u32()
        d_jump = c.u32()
        d_entry = c.u16()
        d_pre = c.u8()
        d_match = c.u8()
        rule = dict(src=src, dst=dst, src_sync=SYNC.get(s_sync, '?'), src_cue_filter=s_cue, fade_out=s_fade,
                    play_post_exit=s_post != 0, fade_in=d_fade, dst_entry=ENTRY.get(d_entry, '?'),
                    dst_cue_filter=d_cue, jump_to_item=d_jump or None, play_pre_entry=d_pre != 0,
                    dst_match_src_cue=d_match != 0, transition_segment=None)
        if c.u8():                           # AllocTransObjectFlag -> AkMusicTransitionObject
            seg = c.u32()
            fade_in, fade_out = _fade(c), _fade(c)
            pre, post = c.u8(), c.u8()
            rule['transition_segment'] = dict(segment=seg, fade_in=fade_in, fade_out=fade_out,
                                              play_pre_entry=pre != 0, play_post_exit=post != 0)
        rules.append(rule)
    return rules


# ------------------------------------------------------------------------------------------------ HIRC objects

def _parse_state(c, obj):
    """CAkState: AkPropBundle<float>: u8 count, ids (u8, AkRTPC_ParameterID), then f32 values."""
    n = c.u8()
    ids = [c.u8() for _ in range(n)]
    obj['state_props'] = {PARAM_ID.get(i, '?'): c.f32() for i in ids}


def _parse_action(c, obj):
    """CAkAction: u16 action type, then the target id (idExt). The action-specific rest is skipped."""
    obj['action_type'] = c.u16()
    obj['kind'] = _action_kind(obj['action_type'])
    obj['idExt'] = c.u32()


def _parse_event(c, obj):
    obj['actions'] = [c.u32() for _ in range(c.var())]


def _parse_segment(c, obj, feedback):
    """CAkMusicSegment: MusicNodeParams, f64 duration, markers (u32 id, f64 position, u32 name size + name)."""
    obj.update(_music_node_params(c, feedback))
    obj['duration_ms'] = c.d64()
    markers = []
    for _ in range(c.raw32()):
        mid, pos = c.u32(), c.d64()
        size = c.raw32()
        markers.append(dict(id=mid, pos_ms=pos, name=c.string(size) if size else None))
    obj['markers'] = markers


def _parse_source(c):
    """AkBankSourceData: u32 plugin id, u8 stream type, media info (u32 sourceID, u32 size, u8 bits), plugin params
    for source plugins (type 2 / 5). Returns (sourceID, stream type name)."""
    plugin = c.raw32()
    stream = c.u8()
    source_id = c.u32()
    c.skip(4 + 1)                            # uInMemoryMediaSize, uSourceBits
    if plugin and (plugin & 0x0F) in (2, 5):
        c.skip(c.raw32())                    # uSize + plugin parameter block
    return source_id, STREAM_TYPE.get(stream, '?')


def _parse_track(c, obj, feedback):
    """CAkMusicTrack: u8 flags, sources, clips (AkTrackSrcInfo), sub-track count, clip automations, NodeBaseParams,
    track type (+ switch / transition params for type 3), look-ahead time."""
    c.u8()                                   # uFlags
    sources = {}
    for _ in range(c.raw32()):
        sid, stream = _parse_source(c)
        sources[sid] = stream
    clips, subtracks = [], None
    n_clips = c.raw32()
    if n_clips:
        for _ in range(n_clips):
            clips.append(dict(subtrack=c.raw32(), source=c.u32(), play_at_ms=c.d64(), begin_trim_ms=c.d64(),
                              end_trim_ms=c.d64(), src_duration_ms=c.d64()))
        subtracks = c.raw32()                # numSubTrack is only stored when there are clips
    autos = []
    for _ in range(c.raw32()):               # AkClipAutomation
        clip, kind, n = c.raw32(), c.raw32(), c.raw32()
        autos.append(dict(clip=clip, type=CLIP_AUTO.get(kind, '?'), points=_graph(c, n)))
    base = _node_base_params(c, feedback)
    track_type = c.u8()
    if track_type == 3:                      # Switch track: SwitchParams then TransParams (both unused here)
        c.skip(1 + 4 + 4)
        c.skip(4 * c.raw32())
        c.skip(12 + 4 + 4 + 12)
    c.s32()                                  # iLookAheadTime
    obj.update(base)
    obj.update(track_type=TRACK_TYPE.get(track_type, '?'), subtracks=subtracks, clips=clips, sources=sources,
               automation=autos)


def _parse_playlist_item(c):
    """AkMusicRanSeqPlaylistItem: SegmentID, playlistItemID, NumChildren, eRSType, Loop / LoopMin / LoopMax (s16),
    Weight (u32), avoid-repeat count (u16), bIsUsingWeight, bIsShuffle; then NumChildren child items (recursive)."""
    segment, item_id, n_children = c.u32(), c.u32(), c.raw32()
    rs, loop = c.u32(), c.s16()
    c.skip(4)                                # LoopMin, LoopMax
    weight, avoid = c.u32(), c.u16()
    c.u8()                                   # bIsUsingWeight
    shuffle = c.u8()
    d = dict(item_id=item_id, segment=segment or None, mode=RS_TYPE.get(rs, '?'), loop=loop, weight=weight,
             avoid_repeat=avoid, shuffle=shuffle != 0, children=[_parse_playlist_item(c) for _ in range(n_children)])
    if d['segment']:                         # a leaf that plays a segment carries no mode / children
        del d['children']
        d['mode'] = None
    return d


def _parse_ranseq(c, obj, feedback):
    """CAkMusicRanSeqCntr: MusicNodeParams, transition rules, u32 total item count, then the root item (nested)."""
    obj.update(_music_node_params(c, feedback))
    obj['rules'] = _transition_rules(c)
    c.raw32()                                # numPlaylistItems (all levels together)
    obj['items'] = [_parse_playlist_item(c)]


def _parse_switch(c, obj, feedback):
    """CAkMusicSwitchCntr: MusicNodeParams, transition rules, bIsContinuePlayback, tree depth, the game syncs
    (all group ids, then all group types), the decision tree (flat array of 12-byte nodes)."""
    obj.update(_music_node_params(c, feedback))
    obj['rules'] = _transition_rules(c)
    obj['continue_playback'] = c.u8() == 1
    depth = c.raw32()
    obj['args'] = [c.u32() for _ in range(depth)]
    c.skip(depth)                            # eGroupType per argument
    size = c.raw32()
    c.u8()                                   # uMode
    obj['tree'] = _decision_tree(c, size, depth)


def _decision_tree(c, size, depth):
    """AkDecisionTree: a flat array of 12-byte nodes: u32 key, then either u32 audioNodeId (leaf) or u16 first
    child index + u16 child count, then u16 weight, u16 probability. Node 0 is the root (key 0); children of a node
    are contiguous at [idx, idx + count). Nodes `depth` levels below the root are leaves.
    Returns [{'path': [state ids per argument, 0 = any], 'node': id}] in the same order as the XML model."""
    if size % 12:
        raise BinBankError('decision tree size %d is not a multiple of 12' % size)
    nodes = [struct.unpack_from('<IIHH', c.d, c.p + 12 * i) for i in range(size // 12)]
    c.skip(size)
    out = []

    def rec(i, level, path):
        key, word, _weight, _prob = nodes[i]
        key = -1 if key == 0xFFFFFFFF else key
        p = path + [key]
        if level == depth:                   # leaf: `word` is the audio node id
            out.append(dict(path=p[1:], node=-1 if word == 0xFFFFFFFF else word))
            return
        idx, count = word & 0xFFFF, word >> 16
        if idx + count > len(nodes):
            raise BinBankError('decision tree child range %d+%d is outside the tree' % (idx, count))
        for k in range(idx, idx + count):
            rec(k, level + 1, p)
    if nodes:
        rec(0, 0, [])
    return out


# ------------------------------------------------------------------------------------------------ the bank

class BinBank:
    """A Wwise v125 bank read from bytes; the same model as `Bank` (wwiser XML) in extract_dmc5_music.py."""

    def __init__(self, bnk_bytes):
        self.data = bytes(bnk_bytes)
        self.version = self.bank_id = self.language_id = None
        self.feedback = False
        self.media_index = {}                # wem id -> (offset inside the DATA chunk, size)
        self._data_start = None
        self.objs = {}                       # id -> object dict (keys: id, kind, name (= kind), parsed fields)
        self.nodes = {}                      # id -> model dict for every music node reached by walk()
        self._parse()

    # ---- chunks
    def _parse(self):
        d, p = self.data, 0
        hirc = None
        while p + 8 <= len(d):
            tag, size = d[p:p + 4], struct.unpack_from('<I', d, p + 4)[0]
            body = p + 8
            if body + size > len(d):
                raise BinBankError('chunk %r is cut off' % tag)
            if tag == b'BKHD':
                self.version, self.bank_id, self.language_id, fb = struct.unpack_from('<IIII', d, body)
                self.feedback = bool(fb & 1)
                if self.version != 125:
                    raise BinBankError('bank version %d (only Wwise v125 is supported)' % self.version)
            elif tag == b'DIDX':
                for i in range(size // 12):
                    wid, off, sz = struct.unpack_from('<III', d, body + 12 * i)
                    self.media_index[wid] = (off, sz)
            elif tag == b'DATA':
                self._data_start = body
            elif tag == b'HIRC':
                hirc = (body, body + size)
            p = body + size
        if self.version is None:
            raise BinBankError('no BKHD chunk: not a Wwise bank')
        if hirc:
            self._parse_hirc(*hirc)

    def media(self, wem_id):
        """Bytes of an in-bank WEM (DIDX + DATA), or None when it is streamed from a .pck instead."""
        if wem_id not in self.media_index or self._data_start is None:
            return None
        off, size = self.media_index[wem_id]
        return self.data[self._data_start + off:self._data_start + off + size]

    def _parse_hirc(self, start, end):
        d = self.data
        count = struct.unpack_from('<I', d, start)[0]
        p = start + 4
        for _ in range(count):
            if p + 5 > end:
                raise BinBankError('HIRC object header is cut off')
            htype, size = d[p], struct.unpack_from('<I', d, p + 1)[0]
            body, stop = p + 5, p + 5 + size
            if stop > end or size < 4:
                raise BinBankError('HIRC object (type %d) is cut off' % htype)
            obj_id = struct.unpack_from('<I', d, body)[0]
            obj_id = -1 if obj_id == 0xFFFFFFFF else obj_id
            obj = dict(id=obj_id, kind=HIRC_KIND.get(htype, 'HircType%d' % htype), hirc_type=htype)
            c = _Cur(d, body + 4, stop)
            try:
                self._parse_object(htype, c, obj)
            except (BinBankError, struct.error) as e:
                raise BinBankError('%s %d (HIRC offset 0x%x): %s' % (obj['kind'], obj_id, p, e))
            # every fully modelled object must end exactly at its size (an action's tail is skipped on purpose)
            if htype in (1, 4, 10, 11, 12, 13) and c.p != stop:
                raise BinBankError('%s %d: parsed %d of %d bytes' % (obj['kind'], obj_id, c.p - body, size))
            obj['name'] = obj['kind']
            self.objs[obj_id] = obj
            p = stop

    def _parse_object(self, htype, c, obj):
        fb = self.feedback
        if htype == 1:
            _parse_state(c, obj)
        elif htype == 3:
            _parse_action(c, obj)
        elif htype == 4:
            _parse_event(c, obj)
        elif htype == 10:
            _parse_segment(c, obj, fb)
        elif htype == 11:
            _parse_track(c, obj, fb)
        elif htype == 12:
            _parse_switch(c, obj, fb)
        elif htype == 13:
            _parse_ranseq(c, obj, fb)
        # anything else: id + kind only (skipped by its size)

    # ---- model, same behaviour as Bank
    def kind(self, i):
        return self.objs[i]['kind'] if i in self.objs else None

    def events(self):
        """Ids of every CAkEvent in the bank."""
        return {i for i, o in self.objs.items() if o['kind'] == 'CAkEvent'}

    def event_target(self, event_id):
        ev = self.objs.get(event_id)
        if ev is None or ev['kind'] != 'CAkEvent':
            raise KeyError('event %d not in bank' % event_id)
        for act_id in ev['actions']:
            tgt = self.objs[act_id].get('idExt')     # KeyError if the action is missing, like Bank
            if tgt in self.objs:
                return tgt
        raise KeyError('event %d plays nothing in this bank' % event_id)

    def _state_chunks(self, o):
        """State-driven property changes: [{group, state, props}]; the values live in separate CAkState objects."""
        out = []
        for gid, states in o.get('state_groups', ()):
            for sid, inst in states:
                pp = {}
                so = self.objs.get(inst)
                if so is not None:
                    for name, v in so.get('state_props', {}).items():
                        if name in ('Volume', 'LPF', 'HPF', 'MakeUpGain', 'Pitch'):
                            pp[name] = v
                out.append(dict(group=gid, state=sid, props=pp))
        return out

    def walk(self, i, parent_meter=None):
        """Build `self.nodes[i]` and everything below it: type, props, meter (own, or None = inherit), rules, children."""
        if i in self.nodes or i not in self.objs:
            return
        o = self.objs[i]
        t = o['kind']
        own = o.get('meter') if t in ('CAkMusicSwitchCntr', 'CAkMusicRanSeqCntr', 'CAkMusicSegment') else None
        m = own or parent_meter
        n = dict(id=i, props=dict(o.get('props', {})), rtpc=o.get('rtpc', []), states=self._state_chunks(o))
        if t == 'CAkMusicSwitchCntr':
            n.update(type='switch', meter=m, rules=o['rules'], children=list(o['children']),
                     continue_playback=o['continue_playback'], args=list(o['args']), tree=self.decision_tree(o))
        elif t == 'CAkMusicRanSeqCntr':
            n.update(type='playlist', meter=m, rules=o['rules'], children=list(o['children']),
                     items=[self.pl_item(x) for x in o['items']])
        elif t == 'CAkMusicSegment':
            n.update(type='segment', meter=m, duration_ms=o['duration_ms'], markers=[dict(x) for x in o['markers']],
                     children=list(o['children']))
        elif t == 'CAkMusicTrack':
            n.update(type='track', track_type=o['track_type'], subtracks=o['subtracks'],
                     clips=[dict(x) for x in o['clips']], sources=dict(o['sources']), automation=o['automation'],
                     children=[])
        else:
            n.update(type=t, children=[])
        self.nodes[i] = n
        for c in n['children']:
            self.walk(c, m)
        for r in n.get('rules', []):
            ts = r['transition_segment']
            if ts:
                self.walk(ts['segment'], m)

    def pl_item(self, it):
        """A playlist item as the model shows it (items are already parsed into this form)."""
        d = dict(it)
        if 'children' in d:
            d['children'] = [self.pl_item(x) for x in it['children']]
        return d

    def decision_tree(self, o):
        """The switch's decision tree: [{'path': [state ids per argument, 0 = any], 'node': id}]."""
        return [dict(path=list(e['path']), node=e['node']) for e in o['tree']]
