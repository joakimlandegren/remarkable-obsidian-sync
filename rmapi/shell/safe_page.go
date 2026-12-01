package shell

import (
	"errors"
	"fmt"
	"github.com/abiosoft/ishell"
	"github.com/ogier/pflag"
)

func updatePageCmd(ctx *ShellCtxt) *ishell.Cmd {
	const usage = "Usage: update-page --document=<UUID> --page=<UUID> --expect-document=<hash> --expect-page=<hash> <local.rm> (synthetic loopback only; real writes disabled)"
	return &ishell.Cmd{Name: "update-page", Help: "guarded replacement of one native page (offline candidate)", LongHelp: usage, Func: func(c *ishell.Context) {
		flags := pflag.NewFlagSet("update-page", pflag.ContinueOnError)
		document := flags.String("document", "", "exact existing document UUID")
		page := flags.String("page", "", "exact existing page UUID")
		documentHash := flags.String("expect-document", "", "original document hash")
		pageHash := flags.String("expect-page", "", "original page SHA-256")
		if err := flags.Parse(c.Args); err != nil {
			c.Err(err)
			return
		}
		if len(flags.Args()) != 1 {
			c.Err(errors.New(usage))
			return
		}
		uploader, ok := ctx.api.(interface {
			ReplaceNativePage(string, string, string, string, string) (bool, error)
		})
		if !ok {
			c.Err(errors.New("native-page operation unavailable"))
			return
		}
		changed, err := uploader.ReplaceNativePage(*document, *page, *documentHash, *pageHash, flags.Args()[0])
		if err != nil {
			c.Err(err)
			return
		}
		c.Println(fmt.Sprintf("Verified native page: changed=%t", changed))
	}}
}
