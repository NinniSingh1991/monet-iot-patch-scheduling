/*
 * Firmware-patch download over NB-IoT (ns-3.32 + LENA-NB + Winner+).
 *
 * Purpose: cross-check of the Python simulator. Measures, per device, the energy and
 * time needed to download a patch of a given size, under realistic contention in one
 * NB-IoT cell, using LENA-NB's own energy state machine (BG96 module values).
 *
 * Transfer pattern: block-wise pull, as in LwM2M firmware update over CoAP (RFC 7959
 * Block2). The device requests block k, the server answers with up to blockSize bytes,
 * the device requests k+1. A request without an answer is repeated after a timeout.
 *
 * Run once with --patchBytes=0 (same seed, same devices) to get the baseline energy of
 * waking up and sending one request; download energy = E(patch) - E(0) per device.
 *
 * Based on examples/lena-nb-5G-scenario.cc from https://github.com/tudo-cni/ns3-lena-nb
 */

#include "ns3/core-module.h"
#include "ns3/point-to-point-module.h"
#include "ns3/internet-module.h"
#include "ns3/applications-module.h"
#include "ns3/mobility-module.h"
#include "ns3/config-store-module.h"
#include "ns3/lte-module.h"
#include <ns3/winner-plus-propagation-loss-model.h>
#include <fstream>
#include <map>
#include <cstring>

using namespace ns3;

NS_LOG_COMPONENT_DEFINE ("PatchDownload");

static std::string g_outFile = "patch.csv";

// ------------------------------------------------------------------ helpers

static void
WriteU32 (uint8_t *buf, uint32_t v)
{
  buf[0] = (v >> 24) & 0xff; buf[1] = (v >> 16) & 0xff;
  buf[2] = (v >> 8) & 0xff;  buf[3] = v & 0xff;
}

static uint32_t
ReadU32 (const uint8_t *buf)
{
  return (uint32_t (buf[0]) << 24) | (uint32_t (buf[1]) << 16) |
         (uint32_t (buf[2]) << 8) | uint32_t (buf[3]);
}

// ------------------------------------------------------------------ server

/** Answers "block k" requests with up to blockSize bytes of a patch of patchBytes. */
class PatchServer : public Application
{
public:
  static TypeId GetTypeId ()
  {
    static TypeId tid = TypeId ("ns3::PatchServer").SetParent<Application> ()
      .AddConstructor<PatchServer> ();
    return tid;
  }
  void Setup (uint16_t port, uint32_t patchBytes, uint32_t blockSize)
  {
    m_port = port; m_patchBytes = patchBytes; m_blockSize = blockSize;
  }

private:
  void StartApplication () override
  {
    m_socket = Socket::CreateSocket (GetNode (), UdpSocketFactory::GetTypeId ());
    m_socket->Bind (InetSocketAddress (Ipv4Address::GetAny (), m_port));
    m_socket->SetRecvCallback (MakeCallback (&PatchServer::HandleRead, this));
  }
  void StopApplication () override
  {
    if (m_socket) { m_socket->Close (); }
  }
  void HandleRead (Ptr<Socket> socket)
  {
    Ptr<Packet> p;
    Address from;
    while ((p = socket->RecvFrom (from)))
      {
        if (p->GetSize () < 4) { continue; }
        uint8_t hdr[4];
        p->CopyData (hdr, 4);
        uint32_t k = ReadU32 (hdr);
        uint64_t offset = uint64_t (k) * m_blockSize;
        if (offset >= m_patchBytes) { continue; }
        uint32_t len = std::min<uint64_t> (m_blockSize, m_patchBytes - offset);
        std::vector<uint8_t> buf (len + 4, 0);
        WriteU32 (buf.data (), k);
        socket->SendTo (Create<Packet> (buf.data (), buf.size ()), 0, from);
      }
  }
  Ptr<Socket> m_socket;
  uint16_t m_port = 0;
  uint32_t m_patchBytes = 0;
  uint32_t m_blockSize = 1024;
};

// ------------------------------------------------------------------ client

/** Pulls the patch block by block; logs completion time and retries. */
class PatchClient : public Application
{
public:
  static TypeId GetTypeId ()
  {
    static TypeId tid = TypeId ("ns3::PatchClient").SetParent<Application> ()
      .AddConstructor<PatchClient> ();
    return tid;
  }
  void Setup (Address server, uint64_t imsi, uint32_t patchBytes, uint32_t blockSize,
              uint32_t requestBytes, Time timeout, uint32_t maxRetries)
  {
    m_server = server; m_imsi = imsi; m_patchBytes = patchBytes; m_blockSize = blockSize;
    m_requestBytes = std::max<uint32_t> (requestBytes, 4); m_timeout = timeout;
    m_maxRetries = maxRetries;
  }
  ~PatchClient () override { Report (); }

private:
  void StartApplication () override
  {
    m_start = Simulator::Now ();
    m_socket = Socket::CreateSocket (GetNode (), UdpSocketFactory::GetTypeId ());
    m_socket->Bind ();
    m_socket->Connect (m_server);
    m_socket->SetRecvCallback (MakeCallback (&PatchClient::HandleRead, this));
    m_blocks = m_patchBytes == 0 ? 0 : (m_patchBytes + m_blockSize - 1) / m_blockSize;
    if (m_blocks == 0)
      {
        // Baseline run: wake up and send one request, as a "no update" check.
        SendRequest (0);
        m_done = true;
        m_end = Simulator::Now ();
        return;
      }
    SendRequest (0);
  }
  void StopApplication () override
  {
    m_timer.Cancel ();
    if (m_socket) { m_socket->Close (); }
  }
  void SendRequest (uint32_t k)
  {
    std::vector<uint8_t> buf (m_requestBytes, 0);
    WriteU32 (buf.data (), k);
    m_socket->Send (Create<Packet> (buf.data (), buf.size ()));
    m_requests++;
    if (m_blocks > 0)
      {
        m_timer.Cancel ();
        // CoAP-style: the wait doubles with every re-request of the same block.
        m_timer = Simulator::Schedule (Seconds (m_timeout.GetSeconds () * (1u << m_blockRetries)),
                                       &PatchClient::OnTimeout, this, k);
      }
  }
  void OnTimeout (uint32_t k)
  {
    if (m_done || k != m_next) { return; }
    m_retries++;
    if (++m_blockRetries > m_maxRetries) { m_failed = true; m_end = Simulator::Now (); return; }
    SendRequest (k);
  }
  void HandleRead (Ptr<Socket> socket)
  {
    Ptr<Packet> p;
    while ((p = socket->Recv ()))
      {
        if (m_done || p->GetSize () < 4) { continue; }
        uint8_t hdr[4];
        p->CopyData (hdr, 4);
        uint32_t k = ReadU32 (hdr);
        if (k != m_next) { continue; } // late duplicate
        m_received += p->GetSize () - 4;
        m_next++;
        m_blockRetries = 0;
        if (m_next >= m_blocks)
          {
            m_timer.Cancel ();
            m_done = true;
            m_end = Simulator::Now ();
          }
        else
          {
            SendRequest (m_next);
          }
      }
  }
  void Report ()
  {
    if (m_reported) { return; }
    m_reported = true;
    std::ofstream f (g_outFile, std::ios_base::app);
    double dur = (m_done || m_failed) ? (m_end - m_start).GetSeconds () : -1.0;
    f << m_imsi << "," << m_start.GetSeconds () << "," << dur << "," << m_patchBytes << ","
      << m_received << "," << m_requests << "," << m_retries << ","
      << (m_done ? 1 : 0) << "," << (m_failed ? 1 : 0) << "\n";
  }

  Ptr<Socket> m_socket;
  Address m_server;
  uint64_t m_imsi = 0;
  uint32_t m_patchBytes = 0, m_blockSize = 1024, m_requestBytes = 20, m_maxRetries = 10;
  uint32_t m_blocks = 0, m_next = 0, m_requests = 0, m_retries = 0, m_blockRetries = 0;
  uint64_t m_received = 0;
  Time m_timeout, m_start, m_end;
  EventId m_timer;
  bool m_done = false, m_failed = false, m_reported = false;
};

// ------------------------------------------------------------------ main

int
main (int argc, char *argv[])
{
  int seed = 1;
  uint32_t numUes = 50;
  uint32_t patchBytes = 50 * 1024;
  uint32_t blockSize = 1024;     // CoAP Block2 maximum block size
  uint32_t requestBytes = 20;    // CoAP GET with Block2 option, approx.
  double windowS = 600;          // devices start uniformly in [1 s, window]
  double drainS = 3000;          // extra time for slow (deep indoor) devices
  double timeoutS = 60;          // first wait; doubles per re-request of a block
  uint32_t maxRetries = 4;       // per block, as CoAP MAX_RETRANSMIT
  double shareIndoor = 1.0 / 3, shareDeep = 1.0 / 3; // rest outdoor
  double cellsize = 2500;
  bool ciot = true;
  std::string outDir = "out";
  std::string tag = "run";

  CommandLine cmd (__FILE__);
  cmd.AddValue ("seed", "RNG seed", seed);
  cmd.AddValue ("numUes", "Number of devices in the cell", numUes);
  cmd.AddValue ("patchBytes", "Patch size in bytes (0 = baseline run)", patchBytes);
  cmd.AddValue ("blockSize", "Block size in bytes", blockSize);
  cmd.AddValue ("windowS", "Start window in seconds", windowS);
  cmd.AddValue ("drainS", "Extra simulated time in seconds", drainS);
  cmd.AddValue ("timeoutS", "Request timeout in seconds", timeoutS);
  cmd.AddValue ("maxRetries", "Re-requests of one block before giving up", maxRetries);
  cmd.AddValue ("shareIndoor", "Share of indoor devices", shareIndoor);
  cmd.AddValue ("shareDeep", "Share of deep-indoor devices", shareDeep);
  cmd.AddValue ("ciot", "Cellular IoT optimisation", ciot);
  cmd.AddValue ("cellsize", "Cell diameter in metres (devices uniform on the disc)", cellsize);
  cmd.AddValue ("outDir", "Output directory", outDir);
  cmd.AddValue ("tag", "Run tag used in file names", tag);
  cmd.Parse (argc, argv);

  RngSeedManager::SetSeed (seed);
  ConfigStore inputConfig;
  inputConfig.ConfigureDefaults ();

  std::system (("mkdir -p " + outDir).c_str ());
  std::string logdir = outDir + "/" + tag + "_";
  g_outFile = logdir + "patch.csv";
  {
    std::ofstream f (g_outFile);
    f << "imsi,start_s,duration_s,patch_bytes,received_bytes,requests,retries,done,failed\n";
  }

  Ptr<LteHelper> lteHelper = CreateObject<LteHelper> ();
  Ptr<PointToPointEpcHelper> epcHelper = CreateObject<PointToPointEpcHelper> ();
  lteHelper->SetEpcHelper (epcHelper);
  lteHelper->EnableRrcLogging ();
  lteHelper->SetEnbAntennaModelType ("ns3::IsotropicAntennaModel");
  lteHelper->SetUeAntennaModelType ("ns3::IsotropicAntennaModel");
  lteHelper->SetAttribute ("PathlossModel", StringValue ("ns3::WinnerPlusPropagationLossModel"));
  lteHelper->SetPathlossModelAttribute ("HeightBasestation", DoubleValue (50));
  lteHelper->SetPathlossModelAttribute ("Environment", EnumValue (UMaEnvironment));
  lteHelper->SetPathlossModelAttribute ("LineOfSight", BooleanValue (false));
  Config::SetDefault ("ns3::LteHelper::UseIdealRrc", BooleanValue (false));
  Config::SetDefault ("ns3::LteSpectrumPhy::CtrlErrorModelEnabled", BooleanValue (false));
  Config::SetDefault ("ns3::LteSpectrumPhy::DataErrorModelEnabled", BooleanValue (false));

  Ptr<Node> pgw = epcHelper->GetPgwNode ();
  NodeContainer remoteHostContainer;
  remoteHostContainer.Create (1);
  Ptr<Node> remoteHost = remoteHostContainer.Get (0);
  InternetStackHelper internet;
  internet.Install (remoteHostContainer);

  PointToPointHelper p2ph;
  p2ph.SetDeviceAttribute ("DataRate", DataRateValue (DataRate ("100Gb/s")));
  p2ph.SetDeviceAttribute ("Mtu", UintegerValue (1500));
  p2ph.SetChannelAttribute ("Delay", TimeValue (MilliSeconds (10)));
  NetDeviceContainer internetDevices = p2ph.Install (pgw, remoteHost);
  Ipv4AddressHelper ipv4h;
  ipv4h.SetBase ("1.0.0.0", "255.0.0.0");
  Ipv4InterfaceContainer internetIpIfaces = ipv4h.Assign (internetDevices);
  Ipv4Address remoteHostAddr = internetIpIfaces.GetAddress (1);

  Ipv4StaticRoutingHelper ipv4RoutingHelper;
  Ptr<Ipv4StaticRouting> remoteHostStaticRouting =
    ipv4RoutingHelper.GetStaticRouting (remoteHost->GetObject<Ipv4> ());
  remoteHostStaticRouting->AddNetworkRouteTo (Ipv4Address ("7.0.0.0"), Ipv4Mask ("255.0.0.0"), 1);

  NodeContainer enbNodes;
  enbNodes.Create (1);
  Ptr<ListPositionAllocator> enbPos = CreateObject<ListPositionAllocator> ();
  enbPos->Add (Vector (cellsize / 2, cellsize / 2, 25));
  MobilityHelper mobilityEnb;
  mobilityEnb.SetMobilityModel ("ns3::ConstantPositionMobilityModel");
  mobilityEnb.SetPositionAllocator (enbPos);
  mobilityEnb.Install (enbNodes);

  // Devices: outdoor (z=1.5), indoor (z=0: +15.4 dB), deep indoor (z<0: +20.9 dB)
  NodeContainer ueNodes;
  ueNodes.Create (numUes);
  uint32_t nIndoor = uint32_t (numUes * shareIndoor + 0.5);
  uint32_t nDeep = uint32_t (numUes * shareDeep + 0.5);
  if (nIndoor + nDeep > numUes) { nDeep = numUes - nIndoor; }
  uint32_t nOut = numUes - nIndoor - nDeep;
  Ptr<ListPositionAllocator> uePos = CreateObject<ListPositionAllocator> ();
  auto addGroup = [&] (uint32_t n, double z) {
    ObjectFactory f;
    f.SetTypeId ("ns3::UniformDiscPositionAllocator");
    f.Set ("X", StringValue (std::to_string (cellsize / 2)));
    f.Set ("Y", StringValue (std::to_string (cellsize / 2)));
    f.Set ("Z", DoubleValue (z));
    f.Set ("rho", DoubleValue (cellsize / 2));
    Ptr<PositionAllocator> a = f.Create ()->GetObject<PositionAllocator> ();
    for (uint32_t i = 0; i < n; ++i) { uePos->Add (a->GetNext ()); }
  };
  addGroup (nOut, 1.5);
  addGroup (nIndoor, 0.0);
  addGroup (nDeep, -1.5);
  MobilityHelper mobilityUe;
  mobilityUe.SetMobilityModel ("ns3::ConstantPositionMobilityModel");
  mobilityUe.SetPositionAllocator (uePos);
  mobilityUe.Install (ueNodes);

  NetDeviceContainer enbLteDevs = lteHelper->InstallEnbDevice (enbNodes);
  NetDeviceContainer ueLteDevs = lteHelper->InstallUeDevice (ueNodes);
  internet.Install (ueNodes);
  epcHelper->AssignUeIpv4Address (NetDeviceContainer (ueLteDevs));
  for (uint32_t u = 0; u < ueNodes.GetN (); ++u)
    {
      Ptr<Ipv4StaticRouting> r =
        ipv4RoutingHelper.GetStaticRouting (ueNodes.Get (u)->GetObject<Ipv4> ());
      r->SetDefaultRoute (epcHelper->GetUeDefaultGatewayAddress (), 1);
    }

  Ptr<UniformRandomVariable> startVar = CreateObject<UniformRandomVariable> ();
  uint16_t port = 3000;
  for (uint32_t i = 0; i < numUes; ++i)
    {
      lteHelper->AttachSuspendedNb (ueLteDevs.Get (i), enbLteDevs.Get (0));
      Ptr<LteUeNetDevice> ueDev = ueLteDevs.Get (i)->GetObject<LteUeNetDevice> ();
      Ptr<LteUeRrc> ueRrc = ueDev->GetRrc ();
      ueRrc->EnableLogging ();
      ueRrc->SetAttribute ("CIoT-Opt", BooleanValue (ciot));
      ueRrc->SetAttribute ("EDT", BooleanValue (false));

      ++port;
      Ptr<PatchServer> server = CreateObject<PatchServer> ();
      server->Setup (port, patchBytes, blockSize);
      remoteHost->AddApplication (server);
      server->SetStartTime (Seconds (0.5));

      Ptr<PatchClient> client = CreateObject<PatchClient> ();
      client->Setup (InetSocketAddress (remoteHostAddr, port), ueDev->GetImsi (), patchBytes,
                     blockSize, requestBytes, Seconds (timeoutS), maxRetries);
      ueNodes.Get (i)->AddApplication (client);
      client->SetStartTime (Seconds (startVar->GetValue (1.0, windowS)));
    }

  for (uint32_t i = 0; i < ueNodes.GetN (); ++i)
    {
      Ptr<LteUeNetDevice> ueDev = ueLteDevs.Get (i)->GetObject<LteUeNetDevice> ();
      ueDev->GetRrc ()->SetLogDir (logdir);
      ueDev->GetMac ()->SetLogDir (logdir);
    }
  enbLteDevs.Get (0)->GetObject<LteEnbNetDevice> ()->GetRrc ()->SetLogDir (logdir);

  Simulator::Stop (Seconds (windowS + drainS));
  Simulator::Run ();
  Simulator::Destroy (); // writes <logdir>Energy.log (imsi, CE level, J remaining, fraction)
  return 0;
}
