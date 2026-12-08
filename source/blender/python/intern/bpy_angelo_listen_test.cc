/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * AllowAddOnServers' native layer (bpy_angelo_listen.hh): once installed, a `listen()` this test binary makes through
 * its own import of the system's `listen` (as a library an add-on loads makes it) is judged. Refused, it fails with
 * EACCES (WSAEACCES); the descriptor Angelo's own code allowed listens; lifted, everything listens again; a refusal
 * records the image that listened. The running app's proof (Python's `_socket`, loaded after start-up, listening past
 * Python's own guard) is the background suite `test_blender_addon_server_startup`.
 */

#include "testing/testing.h"

#include <cerrno>

#ifdef _WIN32
#  include <winsock2.h>
#else
#  include <arpa/inet.h>
#  include <netinet/in.h>
#  include <sys/socket.h>
#  include <unistd.h>
#endif

#include "bpy_angelo_listen.hh"

namespace blender::angelo_listen::tests {

#ifdef _WIN32
using Descriptor = SOCKET;
static int last_error()
{
  return WSAGetLastError();
}
static void close_descriptor(const Descriptor fd)
{
  closesocket(fd);
}
static constexpr int REFUSED = WSAEACCES;
#else
using Descriptor = int;
static int last_error()
{
  return errno;
}
static void close_descriptor(const Descriptor fd)
{
  close(fd);
}
static constexpr int REFUSED = EACCES;
#endif

class ListenGuard : public testing::Test {
 protected:
  static void SetUpTestSuite()
  {
#ifdef _WIN32
    WSADATA data;
    WSAStartup(MAKEWORD(2, 2), &data);
#endif
    install();
  }
  void TearDown() override
  {
    set_refused(false);
    char paths[16][PATH_SIZE];
    take_refusals(paths, 16);
  }
  static Descriptor bound()
  {
    const Descriptor fd = socket(AF_INET, SOCK_STREAM, 0);
    sockaddr_in address = {};
    address.sin_family = AF_INET;
    address.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
    bind(fd, reinterpret_cast<sockaddr *>(&address), sizeof(address));
    return fd;
  }
};

TEST_F(ListenGuard, NothingIsRefusedUntilTheGuardSaysSo)
{
  EXPECT_TRUE(installed());
  const Descriptor fd = bound();
  EXPECT_EQ(listen(fd, 4), 0);
  close_descriptor(fd);
}

TEST_F(ListenGuard, RefusedListensFailAndAreRecordedWithTheirImage)
{
  set_refused(true);
  const Descriptor fd = bound();
  EXPECT_NE(listen(fd, 4), 0);
  EXPECT_EQ(last_error(), REFUSED);
  close_descriptor(fd);
  char paths[16][PATH_SIZE];
  ASSERT_EQ(take_refusals(paths, 16), 1u);
  EXPECT_NE(paths[0][0], '\0') << "the image that listened";
  EXPECT_EQ(take_refusals(paths, 16), 0u) << "taken once";
}

TEST_F(ListenGuard, OnlyTheAllowedDescriptorListensAndOnlyUntilDone)
{
  set_refused(true);
  const Descriptor mine = bound(), other = bound();
  ASSERT_TRUE(allow(intptr_t(mine)));
  EXPECT_NE(listen(other, 4), 0);
  EXPECT_EQ(listen(mine, 4), 0);
  done(intptr_t(mine));
  close_descriptor(mine);
  const Descriptor again = bound();
  EXPECT_NE(listen(again, 4), 0) << "a descriptor number reused after done() is not allowed";
  close_descriptor(again);
  close_descriptor(other);
}

TEST_F(ListenGuard, LiftedEverythingListensAgain)
{
  set_refused(true);
  set_refused(false);
  const Descriptor fd = bound();
  EXPECT_EQ(listen(fd, 4), 0);
  close_descriptor(fd);
}

TEST_F(ListenGuard, TheAllowedTableRefusesWhenFullAndRecovers)
{
  for (intptr_t fd = 1000; fd < 1032; fd++) {
    ASSERT_TRUE(allow(fd));
  }
  EXPECT_FALSE(allow(2000));
  for (intptr_t fd = 1000; fd < 1032; fd++) {
    done(fd);
  }
  EXPECT_TRUE(allow(2000));
  done(2000);
}

}  // namespace blender::angelo_listen::tests
