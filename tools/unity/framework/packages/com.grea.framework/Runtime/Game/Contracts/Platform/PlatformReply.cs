using System;
using System.Collections.Generic;
using System.Threading;
using System.Threading.Tasks;

namespace Grea.Game.Platform
{
    // The conclusion a caller branches on. Unknown: the request went out and nobody can say what came of it (a
    // payment the player may have completed); ask the server.
    public enum PlatformStatus { Ok, Canceled, Failed, Unavailable, Unknown }

    // Why an operation did not succeed. Stable across channels; a channel's own code goes to ChannelCode.
    public enum PlatformError
    {
        None,
        // The player closed the login, the payment or the ad.
        UserCanceled,
        // The caller's CancellationToken ended the wait.
        CallerCanceled,
        // The wait went past the call's time limit.
        TimedOut,
        // The channel or the server could not be reached.
        Network,
        // This channel has no such capability.
        NotSupported,
        // Privacy authorization was not given; the channel was not called.
        PrivacyNotAuthorized,
        NotLoggedIn,
        // Another operation of the same port is still running.
        Busy,
        // No ad to show.
        NoFill,
        RateLimited,
        InvalidArgument,
        // The request went out and its result is not known.
        ResultUnknown,
        // Local storage the flow depends on failed.
        Storage,
        // Any other channel error; the channel's own code is in ChannelCode.
        ChannelError,
    }

    // What a platform operation came to. Expected outcomes (cancel, failure, no support, time-out) are replies, never
    // exceptions. Value means something only when Status is Ok. ChannelCode and Message are for logs: they carry no
    // player data and callers do not branch on them.
    public sealed class PlatformReply<T>
    {
        PlatformReply(PlatformStatus status, PlatformError error, T value, string channelCode, string message)
        {
            Status = status;
            Error = error;
            Value = value;
            ChannelCode = channelCode;
            Message = message;
        }

        public PlatformStatus Status { get; }
        public PlatformError Error { get; }
        public T Value { get; }
        public string ChannelCode { get; }
        public string Message { get; }
        public bool IsOk => Status == PlatformStatus.Ok;

        public static PlatformReply<T> Ok(T value) => new PlatformReply<T>(PlatformStatus.Ok, PlatformError.None, value, null, null);

        public static PlatformReply<T> Of(PlatformStatus status, PlatformError error, string channelCode = null, string message = null)
        {
            if (status == PlatformStatus.Ok) throw new ArgumentException("Use Ok for a successful reply", nameof(status));
            if (error == PlatformError.None) throw new ArgumentException("A reply that is not Ok needs an error", nameof(error));
            return new PlatformReply<T>(status, error, default(T), channelCode, message);
        }

        public static PlatformReply<T> Canceled(PlatformError error = PlatformError.UserCanceled) => Of(PlatformStatus.Canceled, error);
        public static PlatformReply<T> Failed(PlatformError error, string channelCode = null, string message = null) =>
            Of(PlatformStatus.Failed, error, channelCode, message);
        public static PlatformReply<T> Unavailable(string message = null) => Of(PlatformStatus.Unavailable, PlatformError.NotSupported, null, message);
        public static PlatformReply<T> Unknown(PlatformError error = PlatformError.ResultUnknown) => Of(PlatformStatus.Unknown, error);

        // The same outcome for another value type; only for replies that are not Ok.
        public PlatformReply<TOther> As<TOther>()
        {
            if (IsOk) throw new InvalidOperationException("An Ok reply carries a value; build the new reply from it");
            return PlatformReply<TOther>.Of(Status, Error, ChannelCode, Message);
        }

        public override string ToString() => IsOk ? "Ok" : Status + "/" + Error + (ChannelCode == null ? "" : " (" + ChannelCode + ")");
    }

    public sealed class PlatformCallOptions
    {
        public static readonly PlatformCallOptions Default = new PlatformCallOptions();

        // Null keeps the port's own limit. Zero or less means no limit.
        public PlatformCallOptions(TimeSpan? timeout = null) { Timeout = timeout; }

        public TimeSpan? Timeout { get; }

        internal TimeSpan? Resolve(TimeSpan? portDefault)
        {
            var value = Timeout ?? portDefault;
            return value.HasValue && value.Value > TimeSpan.Zero ? value : null;
        }
    }

    // Runs one platform call with a time limit and the caller's cancellation. Both end only the wait: the channel may
    // still finish (a payment may still be paid), so a call whose result matters answers Unknown when abandoned. The
    // delay is injectable: a WebGL build without timer threads passes one driven by frames, tests pass one they control.
    public sealed class PlatformCalls
    {
        readonly Func<TimeSpan, CancellationToken, Task> delay;

        public PlatformCalls(Func<TimeSpan, CancellationToken, Task> delay = null)
        {
            this.delay = delay ?? Task.Delay;
        }

        public Task Delay(TimeSpan time, CancellationToken cancel) => delay(time, cancel);

        public async Task<PlatformReply<T>> Run<T>(Func<CancellationToken, Task<PlatformReply<T>>> start, TimeSpan? timeout, CancellationToken cancel,
                                                   bool resultMatters = false)
        {
            if (start == null) throw new ArgumentNullException(nameof(start));
            if (cancel.IsCancellationRequested) return PlatformReply<T>.Canceled(PlatformError.CallerCanceled);
            using (var linked = CancellationTokenSource.CreateLinkedTokenSource(cancel))
            {
                Task<PlatformReply<T>> work;
                try
                {
                    work = start(linked.Token);
                }
                catch (Exception e)
                {
                    return PlatformReply<T>.Failed(PlatformError.ChannelError, null, e.GetType().Name);
                }
                if (work == null) return PlatformReply<T>.Failed(PlatformError.ChannelError, null, "no reply");
                if (!work.IsCompleted)
                {
                    var abandoned = new TaskCompletionSource<bool>();
                    using (cancel.Register(() => abandoned.TrySetResult(true)))
                    {
                        var waits = new List<Task> { work, abandoned.Task };
                        Task timer = null;
                        if (timeout.HasValue)
                        {
                            timer = delay(timeout.Value, linked.Token);
                            waits.Add(timer);
                        }
                        var first = await Task.WhenAny(waits);
                        if (first != work)
                        {
                            var error = cancel.IsCancellationRequested ? PlatformError.CallerCanceled : PlatformError.TimedOut;
                            linked.Cancel();
                            Observe(work);
                            if (resultMatters) return PlatformReply<T>.Unknown(error);
                            return error == PlatformError.CallerCanceled ? PlatformReply<T>.Canceled(error) : PlatformReply<T>.Failed(error);
                        }
                    }
                }
                try
                {
                    return await work ?? PlatformReply<T>.Failed(PlatformError.ChannelError, null, "no reply");
                }
                catch (OperationCanceledException)
                {
                    return resultMatters ? PlatformReply<T>.Unknown(PlatformError.CallerCanceled) : PlatformReply<T>.Canceled(PlatformError.CallerCanceled);
                }
                catch (Exception e)
                {
                    return resultMatters
                        ? PlatformReply<T>.Of(PlatformStatus.Unknown, PlatformError.ChannelError, null, e.GetType().Name)
                        : PlatformReply<T>.Failed(PlatformError.ChannelError, null, e.GetType().Name);
                }
            }
        }

        static void Observe(Task task) => task.ContinueWith(t => { _ = t.Exception; }, TaskContinuationOptions.OnlyOnFaulted);
    }
}
