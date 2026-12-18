// SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
// SPDX-License-Identifier: MIT
using System;
using System.Collections.Generic;
using UnityEngine;

// Place on the character's parent in its bind pose. One player owns these transforms.
public sealed class AngeloMotion : MonoBehaviour
{
    public TextAsset Motion;
    public float Speed = 1, Travel = 1, LeftLift, RightLift;
    public bool Playing = true, Loop, TraceFloor;
    public LayerMask FloorMask = Physics.DefaultRaycastLayers;
    public Vector3[] PoseOffsets;
    public float Seconds { get; private set; }

    [Serializable]
    public sealed class Take
    {
        public int version, frames, hips;
        public string engine;
        public string[] bones;
        public int[] legs, parents, poses, releases;
        public float fps;
        public float[] samples, rest, pins;
    }

    Take data;
    Transform[] joints;
    Quaternion[] bind, turns;
    Vector3[] points, rest;
    Quaternion alignment;
    Vector3 origin;
    readonly Dictionary<int, Quaternion> edits = new Dictionary<int, Quaternion>();
    int count;

    void Start()
    {
        if (data == null && !LoadMotion(Motion))
            Debug.LogError("Angelo Motion needs a valid Unity take and matching skeleton in bind pose.", this);
    }

    public bool LoadMotion(TextAsset motion)
    {
        if (!motion) return false;
        Take next;
        try { next = JsonUtility.FromJson<Take>(motion.text); }
        catch (ArgumentException) { return false; }
        if (next == null || next.engine != "UNITY" || next.version != 1 ||
            !(next.fps > 0 && next.fps <= 1000) || next.frames < 2 || next.frames > 10000 ||
            next.bones == null || next.bones.Length < 7 || next.bones.Length > 512) return false;
        int n = next.bones.Length;
        if (next.poses == null || next.poses.Length < 2 || next.releases?.Length != next.poses.Length ||
            next.parents?.Length != n || next.legs?.Length != 6 || next.rest?.Length != n*3 ||
            next.samples?.Length != n*7*next.frames || next.pins?.Length != next.frames*4 ||
            next.hips < 0 || next.hips >= n || next.poses[0] != 0 ||
            next.releases[next.poses.Length-1] != next.frames-1) return false;
        for (int i = 0; i < next.poses.Length; ++i)
            if (next.releases[i] < next.poses[i] || (i > 0 && next.poses[i] <= next.releases[i-1])) return false;
        foreach (int j in next.legs) if (j < 0 || j >= n) return false;
        for (int i = 0; i < next.pins.Length; i += 2)
            if (!(next.pins[i] >= 0 && next.pins[i] < next.frames && next.pins[i+1] >= 0 && next.pins[i+1] <= 1))
                return false;
        foreach (float value in next.samples) if (!(Mathf.Abs(value) < 1e8f)) return false;
        var names = new Dictionary<string, Transform>();
        foreach (var joint in GetComponentsInChildren<Transform>(true))
            if (joint != transform) names[joint.name] = names.ContainsKey(joint.name) ? null : joint;
        var targets = new Transform[n];
        var original = new Vector3[n];
        var rotations = new Quaternion[n];
        var reference = new Vector3[n];
        for (int i = 0; i < n; ++i)
        {
            if (next.parents[i] >= i || next.parents[i] < -1 || string.IsNullOrEmpty(next.bones[i]) ||
                !names.TryGetValue(next.bones[i], out targets[i]) || !targets[i]) return false;
            if (next.parents[i] >= 0 && !targets[i].IsChildOf(targets[next.parents[i]])) return false;
            reference[i] = new Vector3(next.rest[i*3], next.rest[i*3+1], next.rest[i*3+2]);
            int cached = joints == null ? -1 : Array.IndexOf(joints, targets[i]);
            original[i] = cached >= 0 ? rest[cached] : transform.InverseTransformPoint(targets[i].position);
            rotations[i] = cached >= 0 ? bind[cached] : Quaternion.Inverse(transform.rotation) * targets[i].rotation;
        }
        int l = next.legs[0], r = next.legs[3];
        var x = Vector3.ProjectOnPlane(reference[l]-reference[r], Vector3.up);
        var y = Vector3.ProjectOnPlane(original[l]-original[r], Vector3.up);
        if (x.sqrMagnitude < 1e-10f || y.sqrMagnitude < 1e-10f) return false;
        var basis = Quaternion.AngleAxis(Vector3.SignedAngle(x, y, Vector3.up), Vector3.up);
        var offset = original[next.hips] - basis * reference[next.hips];
        for (int i = 0; i < n; ++i)
            if (!(Vector3.Distance(original[i], offset + basis * reference[i]) <= .02f))
            {
                Debug.LogError("Rest pose mismatch at " + next.bones[i], this);
                return false;
            }
        alignment = basis; origin = offset; count = n; joints = targets;
        data = next; bind = rotations; rest = original;
        turns = new Quaternion[n]; points = new Vector3[n];
        Array.Resize(ref PoseOffsets, next.poses.Length);
        edits.Clear();
        Seek(0);
        return true;
    }

    public bool SetPoseTurn(int pose, string bone, Quaternion rotation)
    {
        if (data == null || pose < 0 || pose >= data.poses.Length) return false;
        int i = Array.IndexOf(data.bones, bone);
        if (i < 0) return false;
        edits[pose*count+i] = rotation.normalized;
        return true;
    }

    Vector3 Point(int frame, int bone)
    {
        int i = (frame*count+bone)*7;
        var s = data.samples;
        return origin + alignment * new Vector3(s[i],s[i+1],s[i+2]);
    }

    Quaternion Turn(int frame, int bone)
    {
        int i = (frame*count+bone)*7+3;
        var s = data.samples;
        return new Quaternion(s[i],s[i+1],s[i+2],s[i+3]).normalized;
    }

    void Span(float frame, out int a, out int b, out float t)
    {
        a = 0;
        while (a+1 < data.poses.Length && frame >= data.poses[a+1]) ++a;
        b = Mathf.Min(a+1, data.poses.Length-1);
        t = a == b ? 0 : Mathf.SmoothStep(0, 1, Mathf.InverseLerp(data.releases[a], data.poses[b], frame));
    }

    Vector3 Warp(float frame)
    {
        Span(frame, out int a, out int b, out float t);
        int f = (int)frame;
        var delta = Vector3.Lerp(Point(f,data.hips), Point(Mathf.Min(f+1,data.frames-1),data.hips), frame-f)
                    - Point(0,data.hips);
        delta.y = 0;
        return delta*(Travel-1) + Vector3.Lerp(PoseOffsets[a], PoseOffsets[b], t);
    }

    void RotateTree(int joint, Quaternion q)
    {
        for (int i = joint; i < count; ++i)
        {
            int j = i;
            while (j > joint) j = data.parents[j];
            if (j != joint) continue;
            points[i] = points[joint] + q*(points[i]-points[joint]);
            turns[i] = q*turns[i];
        }
    }

    Vector3 Contact(int side, int foot, int frame)
    {
        int i = frame*4+2*side;
        float weight = data.pins[i+1];
        if (weight <= 0) return points[foot];
        int anchor = (int)data.pins[i];
        var goal = Point(anchor,foot) + Warp(anchor);
        if (TraceFloor && Physics.Raycast(transform.TransformPoint(goal)+Vector3.up*.6f, Vector3.down,
                out var hit, 1.2f, FloorMask, QueryTriggerInteraction.Ignore))
            goal.y = transform.InverseTransformPoint(hit.point).y + rest[foot].y;
        goal.y += side == 0 ? LeftLift : RightLift;
        return Vector3.Lerp(points[foot], goal, weight);
    }

    void Plant(int side, int a, int b, float t)
    {
        int h = data.legs[side*3], k = data.legs[side*3+1], f = data.legs[side*3+2];
        Vector3 target = Vector3.Lerp(Contact(side,f,a), Contact(side,f,b), t);
        Vector3 upper = points[k]-points[h], lower = points[f]-points[k], offset = target-points[h];
        float u = upper.magnitude, l = lower.magnitude;
        if (Mathf.Min(Mathf.Min(u,l),offset.magnitude) < .00001f || Vector3.Distance(target, points[f]) < .00002f) return;
        Vector3 axis = offset.normalized;
        Vector3 pole = Vector3.ProjectOnPlane(upper, axis);
        if (pole.sqrMagnitude < 1e-10f) pole = Vector3.ProjectOnPlane(Vector3.forward, axis);
        float distance = Mathf.Clamp(offset.magnitude, Mathf.Abs(u-l)+1e-6f, u+l-1e-6f);
        float along = (u*u + distance*distance - l*l)/(2*distance);
        Vector3 bend = axis*along + pole.normalized*Mathf.Sqrt(Mathf.Max(0,u*u-along*along));
        Quaternion foot = turns[f];
        RotateTree(h, Quaternion.FromToRotation(upper,bend));
        RotateTree(k, Quaternion.FromToRotation(points[f]-points[k],axis*distance-bend));
        RotateTree(f, foot*Quaternion.Inverse(turns[f]));
    }

    public void Seek(float seconds)
    {
        if (data == null || PoseOffsets == null || PoseOffsets.Length != data.poses.Length ||
            float.IsNaN(seconds) || float.IsInfinity(seconds)) return;
        Seconds = Mathf.Clamp(seconds,0,(data.frames-1)/data.fps);
        float frame = Mathf.Min(Seconds*data.fps,data.frames-1);
        int a = (int)frame, b = Mathf.Min(a+1,data.frames-1);
        float t = frame-a;
        var delta = Warp(frame);
        for (int i = 0; i < count; ++i)
        {
            points[i] = Vector3.Lerp(Point(a,i), Point(b,i), t) + delta;
            turns[i] = alignment * Quaternion.Slerp(Turn(a,i),Turn(b,i),t) * Quaternion.Inverse(alignment) * bind[i];
        }
        if (edits.Count > 0)
        {
            Span(frame, out int p, out int r, out float w);
            for (int i = 0; i < count; ++i)
            {
                bool left = edits.TryGetValue(p*count+i, out var x);
                bool right = edits.TryGetValue(r*count+i, out var y);
                if (left || right) RotateTree(i, Quaternion.Slerp(left ? x : Quaternion.identity,
                                                                  right ? y : Quaternion.identity,w));
            }
        }
        Plant(0,a,b,t); Plant(1,a,b,t);
        for (int i = 0; i < count; ++i)
            joints[i].SetPositionAndRotation(transform.TransformPoint(points[i]), transform.rotation*turns[i]);
    }

    void LateUpdate()
    {
        if (!Playing || data == null) return;
        float next = Seconds + Time.deltaTime*Speed, end = (data.frames-1)/data.fps;
        Seek(Loop && (next < 0 || next > end) ? Mathf.Repeat(next,end) : next);
    }
}
