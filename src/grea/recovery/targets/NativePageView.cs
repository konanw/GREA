// Native paging for exported Creator PageView controls (no source runtime).
using System.Collections.Generic;
using UnityEngine;
using UnityEngine.Events;
using UnityEngine.EventSystems;
using UnityEngine.UI;

/// <summary>
/// Creator PageView semantics on a ScrollRect. The ScrollRect drags the content; on release this component turns one
/// page when the drag passed <c>scrollThreshold</c> of a page or was faster than <c>autoPageTurningThreshold</c>
/// units per second, otherwise it returns to the current page. Pages are the content's children, in order.
/// </summary>
[DisallowMultipleComponent]
[RequireComponent(typeof(ScrollRect))]
public sealed class NativePageView : MonoBehaviour, IBeginDragHandler, IDragHandler, IEndDragHandler
{
    public enum Direction { Horizontal, Vertical }
    public enum SizeMode { Unified, Free }

    [System.Serializable] public sealed class PageEvent : UnityEvent<int> { }

    const int VelocitySamples = 5;

    [SerializeField] Direction direction;
    [SerializeField] SizeMode sizeMode;
    [SerializeField, Range(0, 1)] float scrollThreshold = .5f;
    [SerializeField] float autoPageTurningThreshold = 100;
    [SerializeField] float pageTurningSpeed = .3f;
    [SerializeField, Range(0, 1)] float pageTurningEventTiming = .1f;
    [SerializeField, Range(0, 1)] float brake = .5f;
    [SerializeField] NativePageIndicator indicator;
    [SerializeField] PageEvent onPageTurning = new PageEvent();

    readonly Queue<(float distance, float time)> moves = new Queue<(float, float)>();
    ScrollRect scroll;
    float pressed, last, lastTime;
    bool dragging, turning, notified;
    float from, to, elapsed, total;
    int lastPage;

    public PageEvent OnPageTurning => onPageTurning;
    public Direction PageDirection => direction;
    public int CurrentPage { get; private set; }
    public int PageCount => Content != null ? Content.childCount : 0;

    RectTransform Content => Scroll.content;
    RectTransform View => Scroll.viewport != null ? Scroll.viewport : (RectTransform)transform;
    ScrollRect Scroll => scroll != null ? scroll : scroll = GetComponent<ScrollRect>();
    int Axis => (int)direction;
    // Offsets grow toward later pages: to the left for horizontal paging, upward for vertical paging.
    float Forward => direction == Direction.Horizontal ? -1 : 1;

    public void Configure(Direction pageDirection, SizeMode mode, float threshold, float turningThreshold, float speed, float eventTiming, float scrollBrake)
    {
        direction = pageDirection; sizeMode = mode; scrollThreshold = Mathf.Clamp01(threshold);
        autoPageTurningThreshold = turningThreshold; pageTurningSpeed = Mathf.Max(0, speed);
        pageTurningEventTiming = Mathf.Clamp01(eventTiming); brake = Mathf.Clamp01(scrollBrake);
    }

    public void SetIndicator(NativePageIndicator value) { indicator = value; }

    void Start() { Refresh(); }

    /// <summary>Call after adding or removing pages.</summary>
    public void Refresh()
    {
        if (Content == null) return;
        CurrentPage = Mathf.Clamp(CurrentPage, 0, Mathf.Max(0, PageCount - 1));
        lastPage = Mathf.Clamp(lastPage, 0, Mathf.Max(0, PageCount - 1));
        if (indicator != null) indicator.Show(PageCount, CurrentPage);
    }

    public void ScrollToPage(int page, float seconds = .3f)
    {
        if (Content == null || page < 0 || page >= PageCount) return;
        CurrentPage = page;
        if (indicator != null) indicator.Show(PageCount, page);
        Scroll.StopMovement();
        from = Content.localPosition[Axis]; to = Target(page);
        elapsed = 0; total = Mathf.Max(0, seconds); notified = false; turning = true;
        if (total == 0) Step(1);
    }

    float ViewSize => View.rect.size[Axis];

    /// <summary>Distance from the first page's position to this page's position along the paging direction.</summary>
    float Offset(int page)
    {
        if (sizeMode == SizeMode.Unified) return page * ViewSize;
        // Free mode centres the page in the view.
        var child = Content.GetChild(page) as RectTransform;
        var centre = child != null ? child.localPosition[Axis] + child.rect.center[Axis] : 0;
        return (StartEdge(Content.rect) - centre) * Forward - ViewSize / 2;
    }

    // The content edge that meets the view at the first page: left, or top.
    float StartEdge(Rect rect) => direction == Direction.Horizontal ? rect.xMin : rect.yMax;

    float Target(int page)
    {
        var limit = Mathf.Max(0, Content.rect.size[Axis] - ViewSize);
        return StartEdge(View.rect) - StartEdge(Content.rect) + Forward * Mathf.Clamp(Offset(page), 0, limit);
    }

    bool Local(PointerEventData eventData, out float value)
    {
        var found = RectTransformUtility.ScreenPointToLocalPointInRectangle(View, eventData.position, eventData.pressEventCamera, out var point);
        value = point[Axis];
        return found;
    }

    public void OnBeginDrag(PointerEventData eventData)
    {
        if (eventData.button != PointerEventData.InputButton.Left || !Local(eventData, out last)) return;
        // The press point, not the drag start: the drag threshold is part of the distance.
        pressed = RectTransformUtility.ScreenPointToLocalPointInRectangle(View, eventData.pressPosition, eventData.pressEventCamera, out var start)
            ? start[Axis] : last;
        dragging = true; turning = false; moves.Clear(); lastTime = Time.unscaledTime;
    }

    public void OnDrag(PointerEventData eventData)
    {
        if (!dragging || !Local(eventData, out var now)) return;
        if (moves.Count >= VelocitySamples) moves.Dequeue();
        moves.Enqueue((now - last, Time.unscaledTime - lastTime));
        last = now; lastTime = Time.unscaledTime;
    }

    public void OnEndDrag(PointerEventData eventData)
    {
        if (!dragging) return;
        dragging = false;
        if (Local(eventData, out var now)) last = now;
        var distance = (last - pressed) * Forward;
        var next = CurrentPage + (distance > 0 ? 1 : distance < 0 ? -1 : 0);
        if (next < 0 || next >= PageCount || next == CurrentPage) { ScrollToPage(CurrentPage, pageTurningSpeed); return; }
        var span = sizeMode == SizeMode.Unified ? ViewSize : Mathf.Abs(Offset(next) - Offset(CurrentPage));
        var turn = Mathf.Abs(distance) >= span * scrollThreshold || Mathf.Abs(Velocity()) > autoPageTurningThreshold;
        ScrollToPage(turn ? next : CurrentPage, pageTurningSpeed);
    }

    float Velocity()
    {
        float distance = 0, time = 0;
        foreach (var move in moves) { distance += move.distance; time += move.time; }
        return time <= 0 || time >= .5f ? 0 : distance * (1 - brake) / time;
    }

    void LateUpdate()
    {
        if (!turning) return;
        elapsed += Time.deltaTime;
        Step(total <= 0 ? 1 : Mathf.Clamp01(elapsed / total));
    }

    void Step(float progress)
    {
        var rest = progress - 1;
        var eased = rest * rest * rest * rest * rest + 1;
        var position = Content.localPosition;
        position[Axis] = Mathf.LerpUnclamped(from, to, eased);
        Content.localPosition = position;
        if (progress >= 1) turning = false;
        if (notified || 1 - eased > pageTurningEventTiming) return;
        notified = true;
        if (lastPage == CurrentPage) return;
        lastPage = CurrentPage;
        onPageTurning.Invoke(CurrentPage);
    }
}
