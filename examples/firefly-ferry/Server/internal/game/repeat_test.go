package game

import (
	"context"
	"sync"
	"testing"

	"google.golang.org/protobuf/types/known/anypb"

	ferryv1 "example.com/firefly-ferry/api/ferryv1"
	clientv1 "github.com/konanw/GREA/tools/server-go/framework/api/clientv1"
	v1 "github.com/konanw/GREA/tools/server-go/framework/api/serverv1"
	"github.com/konanw/GREA/tools/server-go/framework/kernel"
	"github.com/konanw/GREA/tools/server-go/framework/testkit"
)

// The numbers in the topic about repeated requests: the phone hears no answer and sends the same upload again and again.
func TestOneOperationCountsOnceHoweverOftenItIsSent(t *testing.T) {
	const times = 50
	p := start(t).signIn("ferryman")
	send := func(operation string, base uint64, pearls string) (*v1.CommandResult, error) {
		packed, _ := anypb.New(&ferryv1.Upload{Save: `{"pearls":` + pearls + `}`, Base: base, Summary: &ferryv1.Summary{Levels: 6, Stars: 15, Saved: 1}})
		out := &v1.CommandResult{}
		return out, p.client.Call(context.Background(), "Execute", &clientv1.ExecuteRequest{PlayerId: p.id, Command: &v1.Command{
			OperationId: operation, Kind: Upload, ConfigVersion: p.config, Payload: packed}}, out)
	}
	operation := kernel.NewID()
	var wait sync.WaitGroup
	var mu sync.Mutex
	fresh, replayed, numbers := 0, 0, map[uint64]int{}
	for range times {
		wait.Go(func() {
			r, err := send(operation, 0, "10")
			mu.Lock()
			defer mu.Unlock()
			up := &ferryv1.Uploaded{}
			if err != nil || r.Code != "APPLIED" || r.Result.UnmarshalTo(up) != nil {
				t.Error(r, err)
				return
			}
			if r.Replayed {
				replayed++
			} else {
				fresh++
			}
			numbers[up.Number]++
		})
	}
	wait.Wait()
	t.Logf("%d times the same upload at once: %d carried out, %d answered from the receipt, save number and answers %v", times, fresh, replayed, numbers)
	if fresh != 1 || replayed != times-1 || numbers[1] != times {
		t.Fatal("it did not count once")
	}
	// The same number with other content is a mistake of the client, not a repetition.
	r, err := send(operation, 1, "9999")
	t.Logf("the same number with other content: %s %s", r.Code, testkit.Code(err))
	if r.Code == "APPLIED" {
		t.Fatal("another upload passed as a repetition")
	}
	// A new number is a new operation; it has to continue the present save.
	r, _ = send(kernel.NewID(), 0, "10")
	t.Logf("a new number for the old save: %s", r.Code)
	if r.Code != Conflict {
		t.Fatal(r.Code)
	}
}
